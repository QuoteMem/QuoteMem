"""The log of the service: what happened, when and where, and never what was said.

This module is the only writer. A line is one JSON object of the fields in `FIELDS`, and a
value enters it only if it is a number, a word the program lists for that field, an id made
here, or the name of a place in the code taken from a code object. There is one function per
event, and none of them takes a text to write down: a value that is no listed word becomes
``other``. So a statement, a name, an address, a key or a path cannot get in, and a forget or
the deletion of a user never has to clean a log.

An exception is read at once and not kept: its class, the program's own code of it, the
numbers of the operating system or the database, and the places in the code, also of up to
four errors behind it (`quotemem.core.failure_reason`). Its text is never read.

`installed` makes a process write its log. It also takes what does not call this module: the
records of Python's ``logging`` and warnings, exceptions of threads, crashes of the interpreter
and stray prints. Of those a line names the place in the code, never the text. A record also
names the failure that was being handled when it was made, and one of the program's own says
its numbers and listed words (`_said`). The lines are held until `open_folder` names the data
folder. Standard output repeats how the service starts and stops, every fault and every record
of the program's own, for a terminal or a container (`terminal.Echo`). A start that is refused
before the folder is opened writes into a log that the folder already has. Without `installed`
(commands, the benchmark service, tests) these go to the error stream, with every request to a
provider that needed a repeat, and nothing is written to a file.

A request has one line (`request`) and an id, which its answer also carries. The id stands on
every line written while the request is served (`serving`), and on those of the background work
it began, the requests to a model provider (`model_call`) among them. The failure behind a
refusal is kept by the request (`hidden`): the answer names only a public code. An Add that
waits because a provider failed says at which stage and how (`add_paused`). People, unknown
tools and unknown models are numbers in the order they appeared since this start, in memory only.

The files are ``log/<day>.jsonl`` in the data folder, a second one of a day after 4 MiB. The
answered requests to a model are by far the most lines, and have files of their own,
``log/<day>.calls.jsonl``, so that they push out no other line. Two processes can write one
file: every line has the id of its run, no file is renamed, and only the process that holds the
store deletes old files (30 days, and `KEEP_BYTES`) and says how the run before it ended.
Lines that cannot be written wait in memory until they can, those of each kind of file by
themselves, and one line says why. After the first `MAX_HELD` lines, only faults can wait.
The live report and the next line kept say how many were lost.

`report` makes a text of the log for whoever repairs the program. It reads the folder, so it
needs no running service and no store that opens, and it checks each line again (`read_line`).
In the process that writes the log it also has the lines that wait. Nothing sends it: the
person reads it and passes it on. `faults` lists the last faults for the console, which says
them in the language of the page.
"""

from __future__ import annotations

import errno
import faulthandler
import io
import json
import logging
import os
import platform
import re
import sys
import threading
import time
import warnings
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import CodeType, FrameType, TracebackType
from typing import Final, Literal, NotRequired, Protocol, TextIO, TypedDict, cast, get_args
from weakref import WeakValueDictionary

import quotemem
from quotemem.core import terminal
from quotemem.core.errors import ERROR_CODES, QuoteMemError
from quotemem.core.failure_reason import (
    UNDECLARED,
    FailureReason,
    FailureTrace,
    failure_reason,
)
from quotemem.core.log_words import (
    CONSOLE_ROUTES,
    CRASHES,
    EVENT_WORK,
    FORGET_STAGES,
    JUDGE_REFUSALS,
    LOCAL_REFUSALS,
    LOGGERS,
    MACHINES,
    METHODS,
    MODEL_CALLS,
    MODEL_FAILURES,
    OWNER_STAGES,
    PROGRAM_FAILURES,
    QUIET_ROUTES,
    READABLE_ENTRIES,
    RECORD_WORDS,
    REFUSAL_KINDS,
    ROUTE_FAMILIES,
    ROUTE_WORK,
    SERVICE_ROUTES,
    SETTING_SOURCES,
    SETTING_VALUES,
    SETTINGS,
    STAGES,
    STEPS,
    SYSTEMS,
    TIMEOUTS,
    TOLD_FAILURES,
    TRAFFIC_FAILURES,
    TRAFFIC_OUTCOMES,
    TRANSPORT_ERRORS,
    TRAY_STAGES,
    Count,
    Work,
    model_failure,
    told_failure,
)
from quotemem.core.model_identity import MODELS
from quotemem.core.platform_files import ensure_private_directory, open_private_file
from quotemem.core.provider_diagnostics import ProviderSchemaReason
from quotemem.core.storage_faults import (
    STORAGE_CODES,
    fault_of_numbers,
    names_damage,
    refused_for_now,
)
from quotemem.core.tool_names import OTHER_TOOL, own_name

LOG_FOLDER: Final = "log"
"""The folder of the log inside the data folder."""
type Kind = Literal["lines", "calls"]
"""``calls``: the requests to a model that were answered; ``lines``: every other line."""
KEEP_DAYS: Final = 30
KEEP_BYTES: Final[dict[Kind, int]] = {"lines": 16 * 1024 * 1024, "calls": 4 * 1024 * 1024}
KEEP_PARTS: Final = 4
"""How many full files hold the bytes kept of one kind; the oldest goes when a new one comes."""
REPEAT_LINES: Final = 10
"""How many equal lines of one minute are written; the rest become one line with ``times``."""
REPEAT_SECONDS: Final = 60.0
MAX_CAUSES: Final = 4
MAX_FRAMES: Final = 12
MAX_SAID: Final = 8
MAX_HELD: Final = 200
"""How many lines of each kind can wait in memory before only faults have room."""
REPORT_LINES: Final[dict[Kind, int]] = {"calls": 500, "lines": 2000}
"""How many of the last lines of each kind a report has."""
REPORT_BYTES: Final = 1024 * 1024
ISSUES_URL: Final = "https://github.com/QuoteMem/QuoteMem/issues"
OTHER: Final = "other"
"""What stands for a word the program does not list."""
ECHO_SECONDS: Final = 1.0
"""How long a stop waits for a terminal that takes no line."""
WARNING: Final = logging.WARNING

type Level = Literal["info", "fault"]
type Event = Literal["start", "phase", "stop", "request", "add_done", "model_call", "fault",
                     "work", "library", "output", "crash"]
type Phase = Literal[
    "configured", "store_open", "probing", "providers_ready", "providers_unavailable",
    "opening", "step", "address_recorded", "serving", "stop_blocked", "memory_arenas",
    "model_downloading", "model_starting", "proxy_used", "proxy_skipped", "closed_to_others",
]
type Ending = Literal["stopped", "crashed", "killed"]


class Place(StrEnum):
    """A place in the program that keeps a failure to itself, or whose work leaves a line."""

    START = "start"
    SERVICE = "service"
    BEFORE_DRAIN = "before_drain"
    BEFORE_CLOSE = "before_close"
    LOG_FOLDER = "log_folder"
    DATA_FOLDER = "data_folder"
    FILE_CLOSE = "file_close"
    ADDRESS_RECORD = "address_record"
    LOCAL_MODEL = "local_model"
    SOURCE_LABELS = "source_labels"
    SPEND_READ = "spend_read"
    SPEND_WRITE = "spend_write"
    THREAD = "thread"
    TRAFFIC = "traffic"
    STORE_DAMAGED = "store_damaged"
    UNRAISABLE = "unraisable"
    TRAY = "tray"
    PHONE = "phone"
    FORGET_INTENT_SWEEP = "forget_intent_sweep"
    MEMORY_SOURCES_SWEEP = "memory_sources_sweep"
    PLACE_MODELS_SWEEP = "place_models_sweep"
    SUBJECT_PHOTOS_SWEEP = "subject_photos_sweep"
    CLOUD = "cloud"
    # Behind an answer.
    ANSWER = "answer"
    ADD_FORGETS = "add_forgets"
    CLIENT_TRACKING = "client_tracking"
    CONSOLE_FILES = "console_files"
    DELIVERED_MESSAGES = "delivered_messages"
    FORGET_RECHECK = "forget_recheck"
    HELD_ITEMS = "held_items"
    HISTORY_GENERATION = "history_generation"
    MEMORY_SOURCES = "memory_sources"
    PRIVATE_VALUES_READ = "private_values_read"
    SEARCH_FORGETS = "search_forgets"
    SETTING_CHANGE = "setting_change"
    SWEEP_PLAN = "sweep_plan"
    # Work that goes on after an answer.
    ADD_OVERTAKEN = "add_overtaken"
    ADD_PAUSED = "add_paused"
    ADD_SET_ASIDE = "add_set_aside"
    CHAT_FORGET = "chat_forget"
    COLD_FINALIZE = "cold_finalize"
    FORGET = "forget"
    FORGET_DEPENDENTS = "forget_dependents"
    IMPORT = "import"
    JUDGE_MEMBER = "judge_member"
    PLACES = "places"
    PLACE_MODELS = "place_models"
    SCOPE = "scope"
    SHARED_WORK = "shared_work"
    VALUE_SWEEP = "value_sweep"
    PRIVACY_REMOVAL = "privacy_removal"
    USER_DELETION = "user_deletion"


_CONSONANTS: Final = "bcdfghjkmnpqrstvwxz"
_LETTERS: Final = bytes(ord(_CONSONANTS[byte % len(_CONSONANTS)]) for byte in range(256))
_ID: Final = re.compile(f"[{_CONSONANTS}]{{10}}")
_NAME: Final = re.compile(r"[A-Za-z0-9_.<>]{1,80}")
_FIELD_PATH: Final = re.compile(r"(?:\w{1,80}|\*)(?:\.(?:\w{1,80}|\*)){0,15}", re.ASCII)
_RELEASE: Final = re.compile(r"\d{1,5}(?:\.\d{1,5}){0,3}")
_TIME: Final = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
_DAY_FILE: Final = re.compile(r"(\d{4}-\d{2}-\d{2})(\.calls)?(?:\.(\d{1,6}))?\.jsonl")
_CRASH_FILE: Final = re.compile(rf"crash-({_ID.pattern})\.txt")
_HTTP_CODE: Final = re.compile(r"http_(\d{3})")
_CRASH_FRAME: Final = re.compile(r'\s*File "(.*)", line (\d{1,9}) in (.+)')


class LogId:
    """An id of the log: ten random consonants, so that it is never a word or a number."""

    __slots__ = ("_text",)

    def __init__(self) -> None:
        self._text = os.urandom(10).translate(_LETTERS).decode("ascii")

    def __str__(self) -> str:
        return self._text


# What a field takes ---------------------------------------------------------------------------
class _Kind(Protocol):
    def write(self, value: object) -> object:
        """What the program's ``value`` becomes in a line, or None to leave the field out."""
        ...

    def admits(self, value: object) -> bool:
        """Whether ``value``, read from a line, can have been written by `write`."""
        ...


class _Word:
    """One of the words listed for the field; the program's own text object is written."""

    def __init__(self, *words: str) -> None:
        self.words = {word: str(word) for word in words}

    def write(self, value: object) -> object:
        return self.words.get(value, OTHER) if isinstance(value, str) else None

    def admits(self, value: object) -> bool:
        return isinstance(value, str) and (value == OTHER or value in self.words)


class _Words:
    """A few of the words listed for the field."""

    def __init__(self, *words: str) -> None:
        self.word = _Word(*words)

    def write(self, value: object) -> object:
        items = cast(tuple[object, ...], value) if type(value) is tuple else ()
        return [self.word.write(item) for item in items[:MAX_CAUSES]
                if isinstance(item, str)] or None

    def admits(self, value: object) -> bool:
        items = _items(value, MAX_CAUSES)
        return items is not None and all(map(self.word.admits, items))


class _Route:
    """The path of a request: a listed route, else the family it belongs to."""

    def __init__(self) -> None:
        self.routes = _Word(*SERVICE_ROUTES, *(f"/console/api/{route}" for route in CONSOLE_ROUTES),
                            *ROUTE_FAMILIES)

    def write(self, value: object) -> object:
        if isinstance(value, str) and value not in self.routes.words:
            return next((family for family in ROUTE_FAMILIES
                         if value.startswith(family + "/")), OTHER)
        return self.routes.write(value)

    def admits(self, value: object) -> bool:
        return self.routes.admits(value)


class _Tool:
    """The service's own word for a tool (``core.tool_names``); a tool's own name is free text."""

    def write(self, value: object) -> object:
        return None if not isinstance(value, str) else value if own_name(value) else OTHER_TOOL

    def admits(self, value: object) -> bool:
        return isinstance(value, str) and own_name(value)


class _Number:
    """A whole number from 0 to ``most``."""

    def __init__(self, most: int = 10**9) -> None:
        self.most = most

    def write(self, value: object) -> object:
        return value if self.admits(value) else None

    def admits(self, value: object) -> bool:
        return type(value) is int and 0 <= value <= self.most


class _Flag:
    def write(self, value: object) -> object:
        return value if self.admits(value) else None

    def admits(self, value: object) -> bool:
        return type(value) is bool


class _Made:
    """An id this module made."""

    def write(self, value: object) -> object:
        return str(value) if type(value) is LogId else None

    def admits(self, value: object) -> bool:
        return isinstance(value, str) and _ID.fullmatch(value) is not None


class _Release:
    """The numbers of a release, from a tuple of numbers."""

    def write(self, value: object) -> object:
        parts = cast(tuple[object, ...], value) if type(value) is tuple else ()
        text = ".".join(str(part) for part in parts if type(part) is int)
        return text if self.admits(text) else None

    def admits(self, value: object) -> bool:
        return isinstance(value, str) and _RELEASE.fullmatch(value) is not None


class _TypeName:
    """The name of a class of the program, from the class."""

    def write(self, value: object) -> object:
        return _shaped(value.__name__) if isinstance(value, type) else None

    def admits(self, value: object) -> bool:
        return _shaped(value) is not None


class _FromCode:
    """What only an exception or a frame gives (`_failure`, `_place`): no caller names it."""

    def __init__(self, check: Callable[[object], bool]) -> None:
        self.check = check

    def write(self, value: object) -> object:
        return None

    def admits(self, value: object) -> bool:
        return self.check(value)


def _shaped(value: object) -> str | None:
    """``value`` when it has the shape of a name in the code."""
    return value if isinstance(value, str) and _NAME.fullmatch(value) else None


def _items(value: object, most: int) -> list[object] | None:
    if not isinstance(value, list) or not value or len(cast(list[object], value)) > most:
        return None
    return cast(list[object], value)


def _is_place(value: object) -> bool:
    items = _items(value, 3)
    return (items is not None and len(items) == 3 and _shaped(items[0]) is not None
            and _COUNT.admits(items[1]) and _shaped(items[2]) is not None)


def _is_places(value: object) -> bool:
    items = _items(value, MAX_FRAMES)
    return items is not None and all(map(_is_place, items))


def _is_refused(value: object) -> bool:
    for item in _items(value, MAX_FRAMES) or [None]:
        pair = _items(item, 2)
        if pair is None or len(pair) != 2 or not isinstance(pair[0], str) \
                or not _FIELD_PATH.fullmatch(pair[0]) or not _REFUSAL.admits(pair[1]):
            return False
    return True


def _is_said(value: object) -> bool:
    for item in _items(value, MAX_SAID) or [None]:
        pair = _items(item, 2)
        if pair is None or len(pair) != 2 or _shaped(pair[0]) is None \
                or _said_value(pair[1]) is None:
            return False
    return True


def _said_value(value: object) -> object:
    """A number or the program's own text object of a listed word; None for anything else."""
    if isinstance(value, str):
        return _RECORD_WORD.words.get(value)
    return value if _COUNT.admits(value) else None


def _is_causes(value: object) -> bool:
    return all(isinstance(item, dict) and all(
        name in _FAILURE_FIELDS and FIELDS[name].admits(part)
        for name, part in cast(dict[str, object], item).items()
    ) for item in _items(value, MAX_CAUSES) or [None])


_COUNT: Final = _Number()
_SYSTEM_NUMBER: Final = _Number(0xFFFFFFFF)
_FLAG: Final = _Flag()
_MADE: Final = _Made()
_CODE: Final = _Word(*sorted(ERROR_CODES), *TRANSPORT_ERRORS)
_MODEL: Final = _Word(*MODELS)
_RECORD_WORD: Final = _Word(*_CODE.words, *MODEL_FAILURES, *JUDGE_REFUSALS, *OWNER_STAGES,
                            *RECORD_WORDS)
_REFUSAL: Final = _Word(*REFUSAL_KINDS)
_ROUTE: Final = _Route()
_VERSION: Final = _Release()
_SYSTEM_REASONS: Final = {
    errno.EACCES: "no_permission", errno.EPERM: "no_permission",
    errno.EADDRINUSE: "port_in_use",
}
_REASON: Final = _Word(*TOLD_FAILURES.values(), *PROGRAM_FAILURES.values(), *MODEL_FAILURES,
                       *_SYSTEM_REASONS.values(), *STORAGE_CODES, "store_damaged", "reply_unusable")
_TYPE: Final = _FromCode(lambda value: _shaped(value) is not None)
_COUNTS: Final[tuple[str, ...]] = get_args(Count.__value__)
_FAILURE_FIELDS: Final = ("why", "inner", "provider_error", "errno", "winerror", "sqlite",
                          "refused", "at")

FIELDS: Final[Mapping[str, _Kind]] = {
    # Every line.
    "t": _FromCode(lambda value: isinstance(value, str) and _TIME.fullmatch(value) is not None),
    "run": _MADE,
    "req": _MADE,
    "event": _Word(*get_args(Event.__value__)),
    "level": _Word(*get_args(Level.__value__)),
    "reason": _REASON,
    "order": _COUNT,
    "lost": _COUNT,
    "times": _COUNT,
    # The failure behind a line, from an exception only.
    "why": _TYPE, "inner": _FromCode(_CODE.admits), "provider_error": _Word(*MODEL_FAILURES),
    "errno": _FromCode(_SYSTEM_NUMBER.admits), "winerror": _FromCode(_SYSTEM_NUMBER.admits),
    "sqlite": _FromCode(_SYSTEM_NUMBER.admits), "refused": _FromCode(_is_refused),
    "at": _FromCode(_is_places), "causes": _FromCode(_is_causes),
    # A request, and the background work it began.
    "first": _MADE, "method": _Word(*METHODS), "route": _ROUTE, "tool": _Tool(),
    "tool_version": _VERSION, "first_search": _FLAG,
    "tool_no": _COUNT, "person": _COUNT, "status": _Number(999), "ms": _COUNT,
    "paused": _Word(*OWNER_STAGES),
    **{name: _COUNT for name in _COUNTS},
    # The program and how it was started.
    "version": _VERSION, "python": _VERSION, "system": _Word(*SYSTEMS),
    "system_version": _VERSION, "machine": _Word(*MACHINES),
    "chat_model": _MODEL, "chat_model_no": _COUNT, "judge_model": _MODEL,
    "judge_model_no": _COUNT, "embedding_model": _MODEL, "embedding_model_no": _COUNT,
    "local_model": _FLAG, "dimensions": _COUNT,
    "add_mode": _Word("full", "lean-local", "agent"),
    "review": _Word("fast", "standard", "full"),
    "privacy": _Word("keep", "off"), "privacy_source": _Word(*SETTING_SOURCES),
    "locked": _FLAG,
    "search_profile": _Word("bench", "interactive"),
    "concurrency": _Word("bench", "interactive"),
    "early_search": _FLAG, "multi_user": _FLAG, "spend_capped": _FLAG,
    # Starting, serving, stopping.
    "phase": _Word(*get_args(Phase.__value__)), "step": _Word(*STEPS),
    "stage": _Word(*STAGES, *FORGET_STAGES, *TRAY_STAGES),
    "port": _Number(65535), "percent": _Number(100), "exit_code": _SYSTEM_NUMBER,
    "signal": _Number(255), "restarts": _COUNT,
    "role": _Word("chat", "judge", "embedding"), "provider_status": _Number(999),
    "arenas": _COUNT, "failed": _FLAG, "runtime_failed": _FLAG, "watchdog": _FLAG,
    "forced": _FLAG, "last": _Word(*get_args(Ending.__value__)), "last_run": _MADE,
    "crash": _Word(*CRASHES.values()),
    "traffic_call_pending": _FLAG, "traffic_outcome": _Word(*TRAFFIC_OUTCOMES),
    "traffic_joined": _FLAG, "traffic_failure": _Word(*TRAFFIC_FAILURES),
    "traffic_pending": _FLAG, "traffic_in_flight": _FLAG, "traffic_retry_ms": _COUNT,
    # Work and faults.
    "place": _Word(*Place), "code": _CODE, "file": _TypeName(),
    "action": _Word("inspect", "resume"), "done": _COUNT, "unread": _COUNT,
    "changed": _Words(*READABLE_ENTRIES),
    "setting": _Word(*SETTINGS), "value": _Word(*SETTING_VALUES),
    "source": _Word(*SETTING_SOURCES),
    # A request to a model provider.
    "call": _Word(*MODEL_CALLS), "provider": _Word("dashscope", "custom", "local"),
    "model": _MODEL, "model_no": _COUNT, "timeout": _Word(*TIMEOUTS), "unreached": _FLAG,
    "tokens_in": _COUNT, "tokens_out": _COUNT, "retries": _COUNT,
    "earlier": _Words(*MODEL_FAILURES, *LOCAL_REFUSALS, *(f"http_{n}" for n in range(300, 600))),
    # What did not call this module.
    "refusals": _Words(*JUDGE_REFUSALS),
    "logger": _Word(*LOGGERS), "severity": _Word("warning", "error", "critical"),
    "said": _FromCode(_is_said),
    "bytes": _COUNT,
}
"""Every field of the log and what it takes."""


# An exception and a place in the code ----------------------------------------------------------
def _places(frames: tuple[tuple[str, int, str], ...]) -> list[list[object]]:
    return [[file, line, function] for file, line, function in frames[-MAX_FRAMES:]
            if _shaped(file) and _shaped(function) and _COUNT.admits(line)]


def _one_failure(entry: FailureTrace) -> dict[str, object]:
    frames = entry.frames
    if entry.origin_frame is not None and entry.origin_frame not in frames[-1:]:
        frames = (*frames, entry.origin_frame)
    found: dict[str, object] = {
        "why": _shaped(entry.exception_type), "inner": _CODE.write(entry.code),
        "provider_error": entry.provider_error,
        "errno": entry.errno, "winerror": entry.winerror, "sqlite": entry.sqlite,
        "refused": [[path, _REFUSAL.write(kind)] for path, kind in entry.refused
                    if _FIELD_PATH.fullmatch(path)],
        "at": _places(frames),
    }
    return {name: value for name, value in found.items() if value is not None and value != []}


def _failures(error: BaseException | FailureReason) -> list[dict[str, object]]:
    """A failure and those behind it; the exception itself is not kept."""
    reason = error if isinstance(error, FailureReason) else failure_reason("", error)
    if not reason.trace:
        return [_one_failure(FailureTrace(
            reason.exception_type or "", reason.code, "root", (), reason.frame, False, False))]
    return [_one_failure(entry) for entry in reason.trace[:1 + MAX_CAUSES]]


def _failure(error: BaseException | FailureReason) -> dict[str, object]:
    """The failure fields of a line."""
    first, *behind = _failures(error)
    return {**first, **({"causes": behind} if behind else {})}


_HIDDEN_FILES: Final = frozenset({__file__, logging.__file__, warnings.__file__})


def _caller() -> FrameType | None:
    """The frame that led here, past this module, ``logging`` and ``warnings``."""
    frame: FrameType | None = sys._getframe(1)  # pyright: ignore[reportPrivateUsage]
    while frame is not None and frame.f_code.co_filename in _HIDDEN_FILES:
        frame = frame.f_back
    return frame


def _place(frame: FrameType | None) -> list[list[object]]:
    if frame is None:
        return []
    code: CodeType = frame.f_code
    return _places(((Path(code.co_filename).name, frame.f_lineno, code.co_name),))


_ARGUMENT: Final = re.compile(r"%%|(?:(\w{1,40})=)?%[-+ #0-9.]*[a-zA-Z]", re.ASCII)


def _said(message: object, values: tuple[object, ...], frame: FrameType | None) -> list[object]:
    """The numbers and the listed words that a record of the program's own is given, each with
    the name it has in the sentence (``stage=%s``). The sentence has to be a constant of the
    code that wrote the record: a name out of any other text could be a person's."""
    if not isinstance(message, str) or frame is None \
            or not any(part is message for part in frame.f_code.co_consts):
        return []
    names = [found[1] for found in _ARGUMENT.finditer(message) if found[0] != "%%"]
    pairs: list[object] = [
        [name, kept] for name, value in zip(names, values, strict=False)
        if name is not None and (kept := _said_value(value)) is not None]
    return pairs[:MAX_SAID]


# The files --------------------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(UTC)


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").removesuffix("+00:00") + "Z"


def is_log_file(name: str) -> bool:
    """Whether the log writes a file of this name."""
    return _DAY_FILE.fullmatch(name) is not None or _CRASH_FILE.fullmatch(name) is not None


def _day_files(folder: Path, kind: Kind = "lines") -> list[tuple[str, int, Path]]:
    """The files of one kind in the log ``folder``: day, part and path, the oldest first."""
    found: list[tuple[str, int, Path]] = []
    for name in os.listdir(folder):
        matched = _DAY_FILE.fullmatch(name)
        if matched is not None and (kind == "calls") is (matched[2] is not None):
            found.append((matched[1], int(matched[3] or 1), folder / name))
    return sorted(found)


def _prune(folder: Path, day: str) -> None:
    """Delete the oldest files past the days kept, and of each kind past its size with a new
    file. The days count from the one after the last day before ``day`` that has a file: a
    clock that runs far ahead for one start deletes nothing."""
    for kind, keep in KEEP_BYTES.items():
        files = _day_files(folder, kind)
        before = max((found for found, *_ in files if found < day), default=day)
        oldest = _days_before(before, KEEP_DAYS - 1)
        total = sum(_size(path) for *_, path in files)
        for found, _, path in files:
            if found >= oldest and total + keep // KEEP_PARTS <= keep:
                break
            total -= _size(path)
            _unlink(path)


def _days_before(day: str, days: int) -> str:
    return (datetime.fromisoformat(day) - timedelta(days=days)).date().isoformat()


def _crash_files(folder: Path) -> list[tuple[str, Path]]:
    """The crash files of ``folder``: the run each belongs to and its path."""
    return sorted((matched[1], folder / name) for name in os.listdir(folder)
                  if (matched := _CRASH_FILE.fullmatch(name)) is not None)


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


type _Unread = dict[str, OSError]
"""The files of the log that could not be read, by name, and why."""


def _read(path: Path, unread: _Unread | None = None) -> bytes:
    """The bytes of a file of the log; none when the process that keeps it has deleted it. One
    that cannot be read is noted in ``unread``, and without that it is an error."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""
    except OSError as error:
        if unread is None:
            raise
        unread.setdefault(path.name, error)
        return b""


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # Windows keeps a file another process has open; a later start deletes it.


class _Files:
    """The dated files of one kind in one log folder; one process appends whole lines."""

    def __init__(self, folder: Path, kind: Kind) -> None:
        self.folder = folder
        self.kind: Kind = kind
        self.holds_store = False
        self._day = ""
        self._descriptor: int | None = None
        self._torn = False

    def append(self, day: str, data: bytes) -> None:
        """Write one line.

        Raises:
            OSError: When it could not be written whole.
            QuoteMemError: When the file is not private to this user.
        """
        if self._descriptor is not None and (day != self._day or self._used_up(len(data))):
            self.close()
        if self._descriptor is None:
            self._open(day, len(data))
        assert self._descriptor is not None
        whole = b"\n" + data if self._torn else data
        try:
            written = os.write(self._descriptor, whole)
        except OSError:
            self.close()
            raise
        self._torn = written != len(whole)
        if self._torn:
            self.close()
            raise OSError(errno.ENOSPC, "The line was not written whole")

    def _used_up(self, more: int) -> bool:
        assert self._descriptor is not None
        state = os.fstat(self._descriptor)
        return state.st_nlink == 0 or state.st_size + more > KEEP_BYTES[self.kind] // KEEP_PARTS

    def _open(self, day: str, more: int) -> None:
        ensure_private_directory(self.folder)
        if self.holds_store:
            _prune(self.folder, day)
        keep, files = KEEP_BYTES[self.kind], _day_files(self.folder, self.kind)
        if not self.holds_store and sum(_size(path) for *_, path in files) >= keep:
            raise OSError(errno.ENOSPC, "The log is full")
        part = max((part for found, part, _ in files if found == day), default=1)
        path = self._path(day, part)
        if _size(path) + more > keep // KEEP_PARTS:
            path = self._path(day, part + 1)
        descriptor = open_private_file(path, os.O_RDWR | os.O_CREAT | os.O_APPEND)
        try:
            # A process that was killed can leave half a line behind.
            self._torn = os.fstat(descriptor).st_size > 0 and (
                os.lseek(descriptor, -1, os.SEEK_END) >= 0 and os.read(descriptor, 1) != b"\n")
        except BaseException:
            os.close(descriptor)
            raise
        self._descriptor, self._day = descriptor, day

    def _path(self, day: str, part: int) -> Path:
        name = day if self.kind == "lines" else f"{day}.{self.kind}"
        return self.folder / (f"{name}.jsonl" if part == 1 else f"{name}.{part}.jsonl")

    def close(self) -> None:
        if self._descriptor is not None:
            os.close(self._descriptor)
            self._descriptor = None


def _runs(folder: Path, unread: _Unread | None = None) -> tuple[str | None, set[str]]:
    """The last run that held the store, and every run that stopped by itself. Each holder names
    the one before it, so the last one is known also when a clock was wrong."""
    holders: dict[str, None] = {}
    followed: set[object] = set()
    stopped: set[str] = set()
    for *_, path in _day_files(folder):
        for raw in _read(path, unread).splitlines():
            if b'"stop"' not in raw and b'"store_open"' not in raw:
                continue
            line = read_line(raw)
            if line is None:
                continue
            if line["event"] == "stop":
                stopped.add(cast(str, line["run"]))
            elif line.get("phase") == "store_open":
                holders[cast(str, line["run"])] = None
                followed.add(line.get("last_run"))
    last = [run for run in holders if run not in followed]
    return last[-1] if last else None, stopped


def read_line(raw: bytes) -> dict[str, object] | None:
    """One line of the log, or None for one this module cannot have written."""
    try:
        line = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(line, dict):
        return None
    fields = cast(dict[str, object], line)
    if not all(name in fields for name in ("t", "run", "event", "level")):
        return None
    if all(name in FIELDS and FIELDS[name].admits(value) for name, value in fields.items()):
        return fields
    return None


class _CrashFile:
    """Where the interpreter writes the frames of a crash (``faulthandler``).

    It holds full paths, so it is never part of a report. The next process that holds the
    store turns it into one ``crash`` line and deletes it (`_Log.hold_store`).
    """

    def __init__(self, folder: Path, run: LogId) -> None:
        self.path = folder / f"crash-{run}.txt"
        self.descriptor = open_private_file(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        self.before = faulthandler.is_enabled()
        faulthandler.enable(self.descriptor, all_threads=False)

    def close(self) -> None:
        faulthandler.disable()
        if self.before and sys.__stderr__ is not None:
            faulthandler.enable(sys.__stderr__)
        os.close(self.descriptor)
        _unlink(self.path)


def _crash_fields(path: Path) -> dict[str, object] | None:
    """What a crash file says: the kind of the crash and its places; None for an empty one."""
    text = _read(path).decode("utf-8", "replace")
    if not text.strip():
        return None
    kind = next((word for sign, word in CRASHES.items() if sign in text), OTHER)
    frames: list[tuple[str, int, str]] = []
    for line in text.splitlines():
        matched = _CRASH_FRAME.fullmatch(line)
        if matched is not None:
            frames.append((re.split(r"[\\/]", matched[1])[-1], int(matched[2]), matched[3]))
    at = _places(tuple(reversed(frames[:MAX_FRAMES])))
    return {"crash": kind, **({"at": at} if at else {})}


# One run ----------------------------------------------------------------------------------------
class _Numbers:
    """Names in the order they appeared since this start, in memory only."""

    def __init__(self, most: int) -> None:
        self.most = most
        self._numbers: dict[str, int] = {}

    def of(self, name: str) -> int | None:
        """The number of ``name``; None once too many have appeared."""
        if name not in self._numbers and len(self._numbers) >= self.most:
            return None
        return self._numbers.setdefault(name, len(self._numbers) + 1)


def _kind_of(line: Mapping[str, object]) -> tuple[object, ...]:
    """What two lines have in common that count as one that came again."""
    at = cast(list[object], line.get("at") or [None])[-1]
    return (
        *(line.get(name) for name in (
            "event", "place", "stage", "file", "route", "status", "code", "why", "inner",
            "call", "provider", "model", "model_no", "provider_error", "provider_status",
            "role", "reason",
            "timeout", "unreached", "errno", "sqlite", "winerror", "exit_code", "signal")),
        tuple(tuple(pair) for pair in cast(list[list[str]], line.get("refused") or [])),
        tuple(cast(list[object], line.get("earlier") or ())),
        tuple(cast(list[object], at)) if isinstance(at, list) and "place" not in line else None)


type _Held = dict[Kind, list[tuple[str, dict[str, object]]]]
"""The lines that wait for each kind of file, the oldest first, with the day of each."""


class _Repeated:
    """How often one line came within the running minute."""

    def __init__(self) -> None:
        self.count = 0
        self.last: dict[str, object] | None = None
        self.echo = False


class _Log:
    """The log of one run of the process.

    Args:
        installed: Whether the process writes files (`installed`); without it a line goes
            to the error stream.
    """

    def __init__(self, *, installed: bool) -> None:
        self.run = LogId()
        self.models = _Numbers(1000)
        self.tools = _Numbers(1000)
        self.people = _Numbers(10_000)
        self.ended = False
        self._searched = False
        self.echo = terminal.Echo() if installed else None
        """What repeats lines at the terminal; None in a process that writes no log."""
        self.files: dict[Kind, _Files] | None = None
        self._lock = threading.RLock()
        self._held: _Held = {kind: [] for kind in KEEP_BYTES}
        self._refused: set[Kind] = set()
        """The kinds of file that take no line now, which one line says (`_refuse`)."""
        self._lost = 0
        self._order = 0
        self._crash: _CrashFile | None = None
        self._repeated: dict[tuple[object, ...], _Repeated] = {}
        self._minute_ends = 0.0

    # Lines
    def emit(self, event: Event, level: Level, *, echo: bool,
             error: BaseException | FailureReason | None = None,
             handled: BaseException | None = None,
             frame: FrameType | None = None, found: Mapping[str, object] | None = None,
             counts: Mapping[str, int] | None = None, **named: object) -> None:
        """Write one line; a failure of the log is counted and never raised. ``handled`` is a
        failure the line stands behind and is not itself about."""
        try:
            moment = _now()
            line: dict[str, object] = {
                "t": _stamp(moment), "run": str(self.run), "event": event, "level": level}
            served = _served.get()
            if served is not None:
                line["req"] = str(served.id)
            if counts:
                named.update((name, counts.get(name)) for name in _COUNTS)
            for name, value in named.items():
                if value is not None and (kept := FIELDS[name].write(value)) is not None:
                    line[name] = kept
            if error is not None:
                line.update(_failure(error))
            if handled is not None:
                line["causes"] = _failures(handled)[:MAX_CAUSES]
            line.update(found or {})
            if "at" not in line and (place := _place(frame)):
                line["at"] = place
            if self.echo is None:
                if echo:
                    with self._lock:
                        terminal.say(json.dumps(line, separators=(",", ":")), error=True)
                return
            with self._lock:
                # Answers and faults go to separate files. A clock change cannot order them.
                if (event == "model_call" and served is not None
                        or line.get("phase") in ("providers_unavailable", "providers_ready")):
                    self._order += 1
                    if self._order <= _COUNT.most:
                        line["order"] = self._order
                if not self._searched and event == "request" and "top_k" in line:
                    line["first_search"] = self._searched = True
                self._unfold(time.monotonic())
                if not self._fold(line, echo):
                    self._write(moment.date().isoformat(), line, echo)
        except Exception:
            self._lost += 1

    def _write(self, day: str, line: dict[str, object], echo: bool) -> None:
        answered = line["event"] == "model_call" and line["level"] == "info"
        kind: Kind = "calls" if answered else "lines"
        waited, held = self._write_held(kind), self._held[kind]
        kept = len(held) < MAX_HELD + (FAULTS if line["level"] == "fault" else 0)
        if kept and self._lost:
            line["lost"], self._lost = min(self._lost, _COUNT.most), 0
        if echo and self.echo is not None:
            self.echo.tell(json.dumps(line, separators=(",", ":")))
        if not kept:
            self._lost += 1
            return
        held.append((day, line))
        if waited:
            self._write_held(kind)

    def _write_held(self, kind: Kind) -> bool:
        """Write the lines that wait for a file of ``kind``, the oldest first, and say whether none
        is left."""
        if self.files is None:
            return False
        file, held, written = self.files[kind], self._held[kind], 0
        refused: OSError | QuoteMemError | None = None
        try:
            for day, line in held:
                file.append(day, json.dumps(line, separators=(",", ":")).encode("ascii") + b"\n")
                written += 1
        except (OSError, QuoteMemError) as error:
            refused = error
        del held[:written]
        if written:
            self._refused.discard(kind)
        # Until the store is held, a full log waits for the process that deletes old files.
        if refused is not None and file.holds_store:
            self._refuse(kind, refused)
        return not held

    def _refuse(self, kind: Kind, error: OSError | QuoteMemError) -> None:
        """Say why the files of ``kind`` take no line: one fault, until all files take lines."""
        told = bool(self._refused)
        self._refused.add(kind)
        if told:
            return
        served = _served.set(None)  # The request whose line met it has no part in it.
        try:
            self.emit("fault", "fault", echo=True, error=error, place=Place.LOG_FOLDER)
        finally:
            _served.reset(served)

    def held(self, kind: Kind = "lines") -> list[dict[str, object]]:
        """The lines that no file of ``kind`` has taken yet."""
        with self._lock:
            return [line for _, line in self._held[kind]]

    def unreported(self) -> int:
        """How many lines were lost since the last one kept."""
        with self._lock:
            return self._lost

    # Repeats
    def _fold(self, line: dict[str, object], echo: bool) -> bool:
        """Whether ``line`` is one too many of its kind in this minute."""
        status = line.get("status")
        limited = (line["level"] == "fault" or line["event"] in ("library", "output")
                   or type(status) is int and status >= 400)
        if not limited:
            return False
        repeated = self._repeated.setdefault(_kind_of(line), _Repeated())
        repeated.count += 1
        if repeated.count <= REPEAT_LINES:
            return False
        repeated.last, repeated.echo = line, echo
        return True

    def _unfold(self, now: float) -> None:
        """At the end of a minute, write one line for the repeats that were left out."""
        if now < self._minute_ends:
            return
        repeats, self._repeated = self._repeated, {}
        self._minute_ends = now + REPEAT_SECONDS
        for repeated in repeats.values():
            if repeated.last is not None:
                line = {**repeated.last, "times": repeated.count - REPEAT_LINES}
                self._write(cast(str, line["t"])[:10], line, repeated.echo)

    # Folder
    def open_folder(self, data_dir: Path) -> None:
        """Begin the files of this run. A folder that cannot be used is a fault and no refusal:
        the lines wait until it can."""
        with self._lock:
            if self.echo is None or self.files is not None:
                return
            folder = data_dir / LOG_FOLDER
            refused: OSError | QuoteMemError | None = None
            try:
                ensure_private_directory(folder)
                self._crash = _CrashFile(folder, self.run)
            except (OSError, QuoteMemError) as error:
                refused = error
            held = sorted((one for kind in self._held.values() for one in kind),
                          key=lambda one: cast(str, one[1]["t"]))
            self._held = {kind: [] for kind in KEEP_BYTES}
            self.files = {kind: _Files(folder, kind) for kind in KEEP_BYTES}
            self.emit("start", "info", echo=True, version=_numbers(quotemem.__version__),
                      python=tuple(sys.version_info[:3]), system=platform.system(),
                      system_version=_numbers(platform.release()), machine=platform.machine())
            if refused is not None:
                self._refuse("lines", refused)
            for day, line in held:
                self._write(day, line, echo=False)

    def hold_store(self) -> None:
        """Take over the folder: delete what is old and say how the last holder ended."""
        with self._lock:
            if self.files is None or self.files["lines"].holds_store:
                return
            for files in self.files.values():
                files.holds_store = True
            folder = self.files["lines"].folder
            try:
                last, stopped = _runs(folder)
                crashed = self._collect_crashes(folder, last, stopped)
                _prune(folder, _now().date().isoformat())
            except OSError as error:
                self._refuse("lines", error)
                last, stopped, crashed = None, set[str](), set[str]()
            ending: Ending | None = None if last is None else (
                "stopped" if last in stopped else "crashed" if last in crashed else "killed")
            self.emit("phase", "info", echo=True, phase="store_open", last=ending,
                      found=None if last is None else {"last_run": last})

    def _collect_crashes(self, folder: Path, last: str | None, stopped: set[str]) -> set[str]:
        """Turn each crash file into a line and delete it. An empty file of a run that is not
        known to have ended may belong to a process that is starting now."""
        crashed: set[str] = set()
        old = time.time() - KEEP_DAYS * 86_400
        for run, path in _crash_files(folder):
            if run == str(self.run):
                continue
            fields = _crash_fields(path)
            if fields is not None and run not in stopped:
                crashed.add(run)
                self.emit("crash", "fault", echo=True, found={"last_run": run, **fields})
            if fields is not None or run in stopped or run == last \
                    or path.stat().st_mtime < old:
                _unlink(path)
        return crashed

    def close(self) -> None:
        """Write what is left and give the files back."""
        with self._lock:
            self._unfold(float("inf"))
            for kind in self._held:
                self._write_held(kind)
            if self._crash is not None:
                self._crash.close()
                self._crash = None
            for files in (self.files or {}).values():
                files.close()
        if self.echo is not None:
            self.echo.close(ECHO_SECONDS)


def _numbers(text: str) -> tuple[int, ...]:
    """The numbers a release starts with."""
    matched = _RELEASE.match(text)
    return tuple(int(part) for part in matched[0].split(".")) if matched else ()


_log: _Log = _Log(installed=False)


# A request ----------------------------------------------------------------------------------------
def _refused(status: int | None, passes: bool) -> bool:
    """A refusal for now or a client error can precede another try."""
    return passes or status is not None and 400 <= status < 500


@dataclass(slots=True)
class Request:
    """What the line of one request, or of the background work it began, will say."""

    id: LogId = field(default_factory=LogId)
    first: LogId | None = None
    """The request whose background work this one asks about, or starts again."""
    counts: dict[str, int] = field(default_factory=dict[str, int])
    """The numbers of its line (`log_words.Count`); others are left out."""
    person: int | None = None
    failure: dict[str, object] | None = None
    """The first fault, or the first refusal if nothing failed."""
    chosen: int | None = None
    """The status chosen for the answer to that failure; it is not sent when whoever asked has
    gone."""
    passes: bool = False
    """Whether that failure is a refusal for now (`storage_faults.refused_for_now`)."""
    background: bool = False
    """Whether its answer is sent, so that nothing more is written of it until it ends."""
    paused: tuple[str, str | None, int | None] | None = None
    """What an Add waits for (`add_paused`)."""
    waited: set[LogId] = field(default_factory=set[LogId])
    """The requests whose work it waits for (`work_waited`)."""

    def about(self, user_id: str) -> None:
        """Whose memories it is about: a number that this start gives the user."""
        self.person = _log.people.of(user_id)

    def failed(self, error: BaseException, status: int | None = None) -> None:
        """Keep the first fault even when an earlier try was refused."""
        passes = refused_for_now(error)
        if self.failure is None or (
                _refused(self.chosen, self.passes) and not _refused(status, passes)):
            self.failure, self.chosen = _failure(error), status
            self.passes = passes

    def follows(self, earlier: Request) -> None:
        """This request asks about, or starts again, the background work of an earlier one."""
        if earlier.id is not self.id:
            self.first = earlier.first or earlier.id


_served: ContextVar[Request | None] = ContextVar("quotemem_log_request", default=None)


def served() -> Request | None:
    """The request that is served now, or whose background work runs now."""
    return _served.get()


@contextmanager
def serving(request: Request) -> Iterator[None]:
    """Give ``request``'s id to every line until the block ends."""
    token = _served.set(request)
    try:
        yield
    finally:
        _served.reset(token)


def asking() -> LogId | None:
    """The id of the request served now; the work it leaves to another thread keeps it."""
    request = _served.get()
    return None if request is None else request.id


def working(asked: LogId | None) -> AbstractContextManager[None]:
    """Give the id of the request that asked for background work to every line of the work
    until the block ends; work that no request asked for gets an id of its own."""
    return serving(Request(asked or LogId(), background=True))


class Asked:
    """What `Askers` knows of one piece of work; it is kept while anybody holds this."""

    __slots__ = ("__weakref__", "id")

    def __init__(self) -> None:
        self.id: LogId | None = None


class Askers:
    """The request that each piece of later work is done for, whichever thread hands it on:
    every line of the work carries that request's id (`working`). Work that no request of this
    start asked for has one id of its own. In memory only.

    Args:
        most: How many are kept beside the held ones (`held`); those not asked about for
            longest are forgotten first.
    """

    def __init__(self, most: int = 4096) -> None:
        self._most = most
        self._lock = threading.Lock()
        self._known: WeakValueDictionary[str, Asked] = WeakValueDictionary()
        self._recent: OrderedDict[str, Asked] = OrderedDict()

    def of(self, work: str, first: LogId | None = None) -> LogId:
        """The id of ``work``, the same at every call; ``first`` becomes it when it has none."""
        with self._lock:
            asked = self._of(work)
            asked.id = asked.id or first or LogId()
            self._recent[work] = asked
            self._recent.move_to_end(work)
            if len(self._recent) > self._most:
                self._recent.popitem(last=False)
            return asked.id

    def held(self, work: str) -> Asked:
        """Keep the id of ``work``, its present or its later one, while the answer is held."""
        with self._lock:
            return self._of(work)

    def _of(self, work: str) -> Asked:
        asked = self._known.get(work)
        if asked is None:
            asked = self._known[work] = Asked()
        return asked


# Taking over a process ----------------------------------------------------------------------------
@contextmanager
def installed(ignored: Callable[[str, object, object], bool] | None = None,
              data_dir: Path | None = None) -> Iterator[None]:
    """Make this process write its log until the block ends, and take the log of its libraries.

    Args:
        ignored: Whether a ``logging`` call (its logger, message and arguments) needs no line.
            It is asked before the text is dropped.
        data_dir: The data folder of a start. A start that is refused before `open_folder`
            uses the existing log only if the folder is neither incompatible nor in use.

    An exception that leaves the block leaves a line and passes on.
    """
    global _log
    before, log = _log, _Log(installed=True)
    factory = logging.getLogRecordFactory()
    shown, thread_hook, unraisable = (
        warnings.showwarning, threading.excepthook, sys.unraisablehook)
    _log, exit_code = log, 1
    logging.setLogRecordFactory(_record_factory(ignored or (lambda _name, _message, _args: False)))
    warnings.showwarning = _warned
    threading.excepthook = _thread_failed
    sys.unraisablehook = _unraisable
    try:
        with terminal.replaced(cast(TextIO, _Dropped()), cast(TextIO, _Dropped())):
            try:
                yield
                exit_code = 0
            except BaseException as error:
                refused = isinstance(error, QuoteMemError) and error.code in {
                    "schema_mismatch", "workspace_locked",
                }
                if data_dir is not None and not refused and _has_log(data_dir):
                    log.open_folder(data_dir)
                if log.files is not None:
                    # Whoever catches it tells the person why.
                    fault(Place.START, error, told=True)
                raise
            finally:
                if log.files is not None and not log.ended:
                    stopped(exit_code)
                log.close()
    finally:
        logging.setLogRecordFactory(factory)
        warnings.showwarning, threading.excepthook, sys.unraisablehook = (
            shown, thread_hook, unraisable)
        _log = before


def _has_log(data_dir: Path) -> bool:
    try:
        return bool(_day_files(data_dir / LOG_FOLDER))
    except OSError:
        return False


def _record_factory(
    ignored: Callable[[str, object, object], bool],
) -> Callable[..., logging.LogRecord]:
    """The maker of every ``logging`` record: it writes the line and gives back an empty record
    below the level of every handler, so that nothing else writes one."""
    def make(name: object, level: int, _file: object, _line: object, message: object,
             args: object, exc_info: object = None, _function: object = None,
             _stack: object = None, **_: object) -> logging.LogRecord:
        if level >= WARNING and isinstance(name, str) and not ignored(name, message, args):
            error = cast(tuple[object, ...], exc_info)[1] if isinstance(exc_info, tuple) else None
            _library(name, level, message,
                     cast(tuple[object, ...], args) if type(args) is tuple else (),
                     error if isinstance(error, BaseException) else None)
        return logging.LogRecord("", -1, "", 0, "", (), None)

    return make


_PROGRAM: Final = __name__.partition(".")[0]


def _library(name: str, level: int, message: object, values: tuple[object, ...],
             error: BaseException | None) -> None:
    """One record. Its failure is the one it was given, or the class of it (``why``); without the
    failure itself, the one that is being handled now stands behind the place of the record
    (``causes``)."""
    severity = "warning" if level < logging.ERROR else (
        "error" if level < logging.CRITICAL else "critical")
    logger, frame = name.partition(".")[0], _caller()
    if error is None:
        error = next((value for value in values if isinstance(value, BaseException)), None)
    handled = sys.exc_info()[1] if error is None else None
    kind = next((value for value in values if isinstance(value, type)), None)
    found = {
        "why": None if kind is None or error is not None else _shaped(kind.__name__),
        "said": _said(message, values, frame) if logger == _PROGRAM else None}
    fault_line = error is not None or handled is not None or level >= logging.ERROR
    _log.emit("library", "fault" if fault_line else "info",
              echo=fault_line or logger == _PROGRAM, error=error, handled=handled, frame=frame,
              found={name: value for name, value in found.items() if value},
              logger=logger, severity=severity)


def _warned(message: object, category: type[Warning], filename: str, lineno: int,
            file: object = None, line: object = None) -> None:
    """``warnings.showwarning``: the class and the place, not the text."""
    frame: FrameType | None = _caller()
    named = frame
    while named is not None and (
            named.f_code.co_filename != filename or named.f_lineno != lineno):
        named = named.f_back
    _log.emit("library", "info", echo=False, frame=named or frame, severity="warning",
              found={"why": category.__name__} if _shaped(category.__name__) else None)


def _thread_failed(failed: threading.ExceptHookArgs) -> None:
    if failed.exc_value is not None and not isinstance(failed.exc_value, SystemExit):
        fault(Place.THREAD, failed.exc_value)


class _Unraisable(Protocol):
    exc_type: type[BaseException]
    exc_value: BaseException | None
    exc_traceback: TracebackType | None


def _unraisable(failed: _Unraisable) -> None:
    if failed.exc_value is not None:
        fault(Place.UNRAISABLE, failed.exc_value)


class _Dropped(io.TextIOBase):
    """Stands where the process's output was. Each printed line leaves the place of the print
    and the number of its bytes; the text is dropped."""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self) -> None:
        super().__init__()
        self.buffer = _DroppedBytes(self)
        self._local = threading.local()

    def writable(self) -> bool:
        return True

    def write(self, text: str, /) -> int:
        self.count(text.encode("utf-8", "replace"))
        return len(text)

    def count(self, data: bytes) -> None:
        """Count printed bytes; a line end closes one line of the print."""
        *lines, rest = data.split(b"\n")
        for line in lines:
            self._printed(len(line))
            self._local.pending = 0
        self._local.pending = getattr(self._local, "pending", 0) + len(rest)

    def _printed(self, size: int) -> None:
        size += getattr(self._local, "pending", 0)
        if size:
            _log.emit("output", "info", echo=False, frame=_caller(), bytes=size)

    def flush(self) -> None:
        if getattr(self._local, "pending", 0):
            self._printed(0)
            self._local.pending = 0


class _DroppedBytes(io.RawIOBase):
    """The binary side of `_Dropped`."""

    def __init__(self, text: _Dropped) -> None:
        super().__init__()
        self._text = text

    def writable(self) -> bool:
        return True

    def write(self, data: object, /) -> int:
        taken = bytes(cast(bytes, data))
        self._text.count(taken)
        return len(taken)


# Events -----------------------------------------------------------------------------------------
def open_folder(data_dir: Path) -> None:
    """Begin the log files of an installed run in a data folder that was accepted."""
    _log.open_folder(data_dir)


def hold_store() -> None:
    """Say that this process holds the store: it judges and prunes what earlier runs left."""
    _log.hold_store()


def configured(
    *, chat_model: str, judge_model: str | None, embedding_model: str, local_model: bool,
    dimensions: int, add_mode: str, review: str, privacy: str, privacy_source: str,
    locked: bool, search_profile: str, concurrency: str, early_search: bool,
    multi_user: bool, spend_capped: bool,
) -> None:
    """The settings a service starts with, each a listed word or a number."""
    numbers = _log.models

    def number(model: str | None) -> int | None:
        return None if model is None or model in MODELS else numbers.of(model)

    _log.emit(
        "phase", "info", echo=True, phase="configured",
        chat_model=chat_model, chat_model_no=number(chat_model),
        judge_model=judge_model, judge_model_no=number(judge_model),
        embedding_model=embedding_model, embedding_model_no=number(embedding_model),
        local_model=local_model, dimensions=dimensions, add_mode=add_mode, review=review,
        privacy=privacy, privacy_source=privacy_source, locked=locked,
        search_profile=search_profile, concurrency=concurrency, early_search=early_search,
        multi_user=multi_user, spend_capped=spend_capped)


def phase(
    name: Phase, *, step: str | None = None, port: int | None = None, percent: int | None = None,
    arenas: int | None = None, told: bool = False,
) -> None:
    """How far the service is. ``told``: the person already reads it at the terminal."""
    _log.emit("phase", "info", echo=not told, phase=name, step=step, port=port, percent=percent,
              arenas=arenas)


def still_opening(thread: int) -> None:
    """The place in the code where ``thread`` is while it opens the store. A start that never
    ends is told by nothing else: it raises nothing."""
    frames: list[tuple[str, int, str]] = []
    frame = sys._current_frames().get(thread)  # pyright: ignore[reportPrivateUsage]
    while frame is not None:
        code = frame.f_code
        frames.append((Path(code.co_filename).name, frame.f_lineno, code.co_name))
        frame = frame.f_back
    _log.emit("phase", "info", echo=False, phase="opening",
              found={"at": _places(tuple(reversed(frames)))})


def providers_unavailable(role: str | None, code: str | None, *, here: bool,
                          error: FailureReason | None = None, reason: str | None = None) -> None:
    """The probe of a provider that did not pass, so that nothing is served; the person reads
    its hint at the terminal. ``role``: whose model it is; the judge can have a provider of its
    own. ``here``: the model runs on this computer. ``error``: why no reply came, which ``code``
    alone does not tell. ``reason``: the probe's word for the failure."""
    status = _HTTP_CODE.fullmatch(code or "")
    _log.emit("phase", "fault", echo=False, error=error, phase="providers_unavailable", role=role,
              reason=reason, code=None if status else code, provider="local" if here else None,
              provider_status=int(status[1]) if status else None)


def stop_blocked(
    *, stage: str, failed: bool, runtime_failed: bool, watchdog: bool,
    error: BaseException | None = None, traffic_call_pending: bool | None = None,
    traffic_outcome: str | None = None, traffic_joined: bool | None = None,
    traffic_failure: str | None = None, traffic_pending: bool | None = None,
    traffic_in_flight: bool | None = None, traffic_retry_ms: int | None = None,
) -> None:
    """A stop that cannot end yet, with the step that holds it."""
    _log.emit(
        "phase", "fault" if failed else "info", echo=True, error=error, phase="stop_blocked",
        stage=stage, failed=failed, runtime_failed=runtime_failed, watchdog=watchdog,
        traffic_call_pending=traffic_call_pending, traffic_outcome=traffic_outcome,
        traffic_joined=traffic_joined, traffic_failure=traffic_failure,
        traffic_pending=traffic_pending, traffic_in_flight=traffic_in_flight,
        traffic_retry_ms=traffic_retry_ms)


def stopped(exit_code: int, *, forced: bool = False) -> None:
    """The end of this run; ``forced`` when the process ends itself without a finished stop."""
    _log.ended = True
    _log.emit("stop", "info", echo=True, exit_code=exit_code, forced=forced or None)
    if _log.echo is not None:
        _log.echo.flush(ECHO_SECONDS)


def request(
    request: Request, *, method: str, route: str, tool: str | None, status: int | None,
    code: str | None, ms: int, settling: bool, tool_version: str | None = None,
) -> None:
    """The one line of a request. The expected answer to a poll (`log_words.QUIET_ROUTES`) and a
    repeated send of an Add that is still running leave none.

    Args:
        request: What the entrance and the handlers kept of it.
        method: The HTTP method.
        route: The path; only a listed route or its family is written.
        tool: The name the tool gave itself (``agent.console.clients.caller``); only the
            service's own word for it is written, else a number.
        tool_version: The release the client explicitly named. Only numbers of known tools stay.
        status: The status of the answer; None when none was sent. Then the one that was
            chosen says whether the failure is a fault (`hidden`).
        code: The code an error answer names.
        ms: How long it took.
        settling: Whether the service is still opening or already stopping: its 503 then is
            the expected answer and no fault, as that of a refusal for now is.
    """
    meant = request.chosen if status is None else status
    # A try that was refused, or refused for now, before the one that answered failed nothing.
    again = status is not None and status < 400 and _refused(request.chosen, request.passes)
    failed = not again and (meant is None or meant >= 500 or meant < 400)
    waited = meant == 503 and (settling or request.passes)
    fault_line = not waited and (
        failed and request.failure is not None or meant is not None and meant >= 500)
    answered = status is not None and status < 400 and request.failure is None
    if (answered or waited) and _ROUTE.write(route) in QUIET_ROUTES \
            or answered and status == 202 and request.first is not None:
        return
    paused, provider_error, provider_status = request.paused or (None, None, None)
    version = (_numbers(tool_version) if tool and own_name(tool) and tool_version
               and "." in tool_version and _VERSION.admits(tool_version) else None)
    _log.emit(
        "request", "fault" if fault_line else "info", echo=fault_line, found=request.failure,
        counts=request.counts, first=request.first, method=method, route=route, tool=tool,
        tool_version=version,
        tool_no=None if tool is None or own_name(tool) else _log.tools.of(tool),
        person=request.person, status=status, code=code, ms=ms, paused=paused,
        provider_error=provider_error, provider_status=provider_status)


def hidden(error: BaseException, *, unnamed: bool = True, status: int | None = None) -> None:
    """Keep the failure behind an answer: in the line of its request, or, where no request has
    a line (the benchmark service), in a line of its own when the answer does not name it
    (``unnamed``). ``status``: the one chosen for the answer, where it is known here."""
    request = _served.get()
    if request is not None:
        request.failed(error, status)
    elif unnamed:
        fault(Place.ANSWER, error)


def add_paused(
    stage: str, *, provider_error: str | None, provider_status: int | None,
) -> None:
    """The Add that is served waits for memories that cannot be made now: a provider failed at
    ``stage``. The line of its request says so. In background work each new reason leaves a line
    at once, because the line of its end can be hours away."""
    request = _served.get()
    if provider_error is not None:
        provider_error = model_failure(provider_error, provider_status)
    paused = (stage, provider_error, provider_status)
    if request is None or request.paused == paused:
        return
    request.paused = paused
    if request.background:
        _log.emit("work", "info", echo=False, place=Place.ADD_PAUSED, paused=stage,
                  provider_error=provider_error, provider_status=provider_status)


def add_set_aside(
    *, requests: int, waiting: int, stage: str | None, provider_error: str | None,
    provider_status: int | None,
) -> None:
    """An Add that could not be finished was set aside so that the ones behind it go on
    (``store.set_aside``): how many of its requests have their result, how many wait to be
    read again, and the provider's failure, if one stopped it."""
    if provider_error is not None:
        provider_error = model_failure(provider_error, provider_status)
    _log.emit("work", "fault" if waiting else "info", echo=False, place=Place.ADD_SET_ASIDE,
              done=requests - waiting, unread=waiting, paused=stage,
              provider_error=provider_error, provider_status=provider_status)


def add_done(*, error: BaseException | None, outcome: Mapping[str, int], ms: int,
             waits: bool) -> None:
    """The background work of an acknowledged Add ended, in the block of `serving` of the
    request that began it. ``waits``: the service stops or its spending is capped, and the Add
    is completed later."""
    request = _served.get()
    fault_line = error is not None and not waits
    _log.emit("add_done", "fault" if fault_line else "info", echo=fault_line, error=error,
              counts=outcome, first=None if request is None else request.first,
              failed=error is not None, ms=ms)


def model_call(
    *, call: str, provider: str | None, model: str, failed: bool, ms: int,
    provider_error: str | None = None, provider_status: int | None = None,
    code: str | None = None, timeout: str | None = None, unreached: bool = False,
    tokens_in: int | None = None, tokens_out: int | None = None, retries: int = 0,
    earlier: tuple[str, ...] = (), error: BaseException | None = None,
) -> None:
    """One request to a model provider, its repeated sends included (``providers.call_log``).

    Args:
        call: What it was for (`log_words.MODEL_CALLS`).
        provider: The provider's settings name, or ``local``; None when it is not known.
        model: The model name sent; only a listed one is written, else a number.
        failed: Whether it gave no usable answer. A process without a log also tells an
            answer that needed a repeat: its error stream is all there is.
        ms: How long it took, waits between the sends included.
        provider_error: How the provider failed (`log_words.MODEL_FAILURES`); the word of its
            status goes before it.
        provider_status: The provider's status in the last send, when that failed.
        code: Why the program itself ended or refused the request.
        timeout: What the last send waited for when its time ended.
        unreached: Whether the last send reached no server.
        tokens_in: The tokens of every reply that reported them.
        tokens_out: The same for the tokens the model wrote.
        retries: How many sends followed the first.
        earlier: Why the sends before the last one failed.
        error: What the program itself failed with.
    """
    if provider_error is not None:
        provider_error = model_failure(provider_error, provider_status)
    _log.emit(
        "model_call", "fault" if failed else "info",
        echo=failed or (retries > 0 and _log.echo is None), error=error,
        call=call, provider=provider, model=model,
        model_no=None if model in MODELS else _log.models.of(model), ms=ms,
        provider_error=provider_error, provider_status=provider_status, code=code,
        timeout=timeout, unreached=unreached or None, tokens_in=tokens_in,
        tokens_out=tokens_out, retries=retries or None, earlier=earlier)


def judge_member_unavailable(refusals: tuple[str, ...]) -> None:
    """No reply of the judge about one memory was accepted; ``refusals`` says why of each."""
    _log.emit("fault", "fault", echo=True, place=Place.JUDGE_MEMBER, refusals=refusals)


def setting_changed(name: str, value: str, source: str) -> None:
    """The person turned a switch or dropped a choice (``core.settings``): what the setting says
    now, and who said it."""
    _log.emit("work", "info", echo=False, place=Place.SETTING_CHANGE, setting=name, value=value,
              source=source)


def fault(
    place: Place, error: BaseException | FailureReason | None, *, stage: str | None = None,
    file: type | None = None, exit_code: int | None = None, restarts: int | None = None,
    told: bool = False,
) -> None:
    """A failure the program keeps to itself. ``exit_code`` is that of another program, below
    zero for the signal that ended it. ``told``: the person reads why elsewhere."""
    ended = 0 if exit_code is None else exit_code
    _log.emit("fault", "fault", echo=not told, error=error, place=place, stage=stage, file=file,
              exit_code=exit_code if ended >= 0 else None, signal=-ended if ended < 0 else None,
              restarts=restarts)


def work(
    place: Place, *, done: int | None = None, unread: int | None = None,
    action: str | None = None, code: str | None = None, waits: bool = False,
) -> None:
    """Work of the service beside the requests, and what it could not do. ``waits``: ``code``
    says what it waits for; that is no fault, and it goes on by itself."""
    fault_line = bool(unread) or code is not None and not waits
    _log.emit("work", "fault" if fault_line else "info", echo=fault_line, place=place, done=done,
              unread=unread, action=action, code=code)


def not_done(place: Place, error: Exception) -> None:
    """Work beside the answers that ``error`` stopped and that is tried again. A refusal for now
    (`storage_faults.refused_for_now`) and the turn of another forget or erasure are what it
    waits for; anything else is a fault."""
    code = error.code if isinstance(error, QuoteMemError) else None
    if refused_for_now(error) or code == "erasure_in_progress":
        work(place, code=code, waits=True)
    else:
        fault(place, error)


def changed_beyond(place: Place, kinds: Iterable[str]) -> None:
    """What the work of ``place`` changed of what a person reads, beyond what it was given to
    change (``store.consent``). Whatever is refused for it leaves a failure of its own."""
    _log.emit("work", "info", echo=True, place=place, changed=tuple(sorted(kinds)))


def work_waited(first: LogId) -> None:
    """The request served now waits for work whose lines carry the id ``first``. When that is
    another request's, one line says so."""
    request = _served.get()
    if request is None or first is request.id or first in request.waited:
        return
    request.waited.add(first)
    _log.emit("work", "info", echo=False, place=Place.SHARED_WORK, first=first)


# A report ---------------------------------------------------------------------------------------
_REPORT_HEAD: Final = """\
QuoteMem report. Written {written} by QuoteMem {version}. All times are UTC.

What this is: what the memory service on this computer did, for whoever repairs it: when, which \
tool, how long it took, error codes and places in the program. Below are the last {lines:,} lines \
of its log with the last {calls:,} answered requests to a model, and before them every start, \
stop, crash and failure of the last {days} days.

What is never in it: no memory, message, question, name, address, key or path. A tool or a model \
that QuoteMem does not know is "other" with a number.

Where to send it: QuoteMem sends nothing by itself. Read this file, then attach it to an issue at \
{issues} . An issue on GitHub is public: everybody can read it. Do not report a security problem \
there: SECURITY.md in the same place says how to do that in private.

"""
_NOTABLE: Final = (b'"level":"fault"', b'"event":"start"', b'"event":"stop"',
                   b'"phase":"configured"', b'"phase":"store_open"')
"""What a line has that a report keeps for `KEEP_DAYS`: failures, and of each start its end, its
settings and how the run before it ended."""
_OPENING: Final = (b'"phase":"step"', b'"phase":"opening"', b'"first_search":true')
"""Opening progress and the first search of a run, when they fit with the faults."""
_UNREAD: Final = "These files of the log could not be read, so their lines are missing: {files}\n\n"
_CUT: Final = "Older lines did not fit into this file.\n\n"
_COUNTED: Final = f"""\
Not every line fitted. Of the failures of one kind on one day, {REPEAT_LINES} stand as they came, \
and one line stands for the earlier ones, with the time of the first and their number (times). A \
refused start that is counted there has no other line.

"""


def report_name() -> str:
    """The file name of a report made now."""
    return f"quotemem-report-{_now().date().isoformat()}.txt"


def report(data_dir: Path) -> str:
    """What the log of ``data_dir`` says, for whoever repairs the program.

    Raises:
        OSError: When the log cannot be read. A file that alone cannot be read is named instead.
    """
    folder = data_dir / LOG_FOLDER
    counted = False
    unread: _Unread = {}
    lines, all_fit = _report_lines(folder, unread, counted=False, opening=True)
    if not all_fit:
        lines, all_fit = _report_lines(folder, unread, counted=False)
    if not all_fit:
        counted = True
        lines, all_fit = _report_lines(folder, unread, counted=True)
    if unread and not lines:
        raise next(iter(unread.values()))
    lost = _log.unreported()
    return "".join((
        _REPORT_HEAD.format(
            written=_now().strftime("%Y-%m-%d %H:%M"), version=quotemem.__version__,
            **REPORT_LINES, days=KEEP_DAYS, issues=ISSUES_URL),
        _UNREAD.format(files=", ".join(sorted(unread))) if unread else "",
        f"Log entries lost since the last entry kept: {lost}\n\n" if lost else "",
        _COUNTED if counted else "", "" if all_fit else _CUT,
        "\n".join(lines) if lines else (
            "The log is empty. Check the folder named by --data-dir. If the first start "
            "failed before logging began, check the terminal or the launcher's message. "
            "Keep private details out of a public issue."), "\n"))


def _report_lines(folder: Path, unread: _Unread, *, counted: bool,
                  opening: bool = False) -> tuple[list[str], bool]:
    """The lines of a report in the order of their time, and whether all of them fit.
    ``counted``: past `REPEAT_LINES`, one line stands for the failures of one kind on one day, and
    a refused start that it stands for has no other line."""
    chosen: list[tuple[str, str]] = []
    failed: dict[int, _RequestKey] = {}
    requests: dict[int, _RequestKey] = {}
    alike: dict[tuple[object, ...], _Alike] = {}
    of_start: dict[object, list[int]] = {}  # Where the lines of each start and its stop are.
    counted_starts: set[object] = set()
    room = REPORT_BYTES
    for line in _told(folder, unread, opening=opening):
        time_, at, run = cast(str, line["t"]), len(chosen), line["run"]
        if line["level"] == "fault" and "reason" not in line:
            reasons = _reasons(line)
            if reasons and _REASON.admits(reasons[0]):
                line["reason"] = reasons[0]
        if counted and line["level"] == "fault":
            same = alike.setdefault((time_[:10], *_kind_of(line)), _Alike())
            same.lines += 1
            if same.lines > REPEAT_LINES:
                same.times += cast(int, line.get("times", 1))
                at = same.at = at if same.at is None else same.at
                line["times"] = min(same.times, _COUNT.most)
                if line.get("place") == Place.START:
                    counted_starts.add(run)
                    for its in of_start.pop(run, ()):
                        room += len(chosen[its][1]) + 1
                        chosen[its] = time_, ""
        elif line["event"] in ("start", "phase", "stop"):
            if run in counted_starts:
                continue
            of_start.setdefault(run, []).append(at)
        text = json.dumps(line, separators=(",", ":"))
        room -= len(text) + 1
        if at < len(chosen):
            room += len(chosen[at][1]) + 1
            chosen[at] = time_, text
            failed.pop(at, None)
            requests.pop(at, None)
        elif room < 0:
            return _in_time(chosen), False
        else:
            chosen.append((time_, text))
        # A grouped line represents one actual request, the one still in that slot.
        if "req" in line:
            key = run, cast(str, line["req"])
            if line["event"] == "request":
                requests[at] = key
            elif line["level"] == "fault":
                failed[at] = key
    # An old background failure can outlive its request in the recent lines.
    # Fill only spare space, so no request displaces a failure.
    missing = set(failed.values()).difference(requests.values())
    for key, line in _related(_texts(folder, unread=unread), missing, "request"):
        missing.remove(key)
        source = json.dumps(line, separators=(",", ":"))
        if len(source) + 1 <= room:
            chosen.append((cast(str, line["t"]), source))
            room -= len(source) + 1
        if not missing:
            break
    return _in_time(chosen), True


@dataclass(slots=True)
class _Alike:
    """The failures of one kind on one day in a report, the newest first."""

    lines: int = 0
    times: int = 0
    at: int | None = None
    """Where the line that stands for the earlier ones is."""


def _told(folder: Path, unread: _Unread, *, opening: bool) -> Iterator[dict[str, object]]:
    """What a report tells: the crashes no line tells yet, then of each kind the last lines and
    the notable ones before them, the newest first."""
    try:
        if folder.is_dir():
            yield from _left_crashes(folder, unread)
    except OSError as error:
        unread.setdefault(LOG_FOLDER, error)
    marks = _NOTABLE + _OPENING if opening else _NOTABLE
    sampled: set[object] = set()
    for kind, most in REPORT_LINES.items():
        seen = 0
        for text in _texts(folder, kind, unread):
            if kind == "calls" and seen >= most:
                break
            for raw in reversed(text.splitlines()):
                if seen >= most and not any(mark in raw for mark in marks):
                    continue
                if (line := read_line(raw)) is not None:
                    if line.get("phase") == "opening":
                        if seen >= most and line["run"] in sampled:
                            continue
                        sampled.add(line["run"])
                    seen += 1
                    yield line


def _texts(folder: Path, kind: Kind = "lines", unread: _Unread | None = None) -> Iterator[bytes]:
    """The log of the last `KEEP_DAYS`, the newest file first. Before the files are the lines that
    none has taken yet (`_Log.held`)."""
    yield b"\n".join(json.dumps(line, separators=(",", ":")).encode() for line in _log.held(kind))
    oldest = _days_before(_now().date().isoformat(), KEEP_DAYS)
    try:
        files = _day_files(folder, kind) if folder.is_dir() else []
    except OSError as error:
        if unread is None:
            raise
        unread.setdefault(LOG_FOLDER, error)
        return
    for day, _, path in reversed(files):
        if day >= oldest:
            yield _read(path, unread)


type _RequestKey = tuple[object, str]
"""The start and the request id within it."""


def _related(
    texts: Iterable[bytes], keys: Collection[_RequestKey], event: Literal["request", "model_call"],
) -> Iterator[tuple[_RequestKey, dict[str, object]]]:
    """Checked lines for retained faults, newest files first."""
    if not keys:
        return
    ids = {req.encode() for _, req in keys}
    mark = f'"event":"{event}"'.encode()
    for text in texts:
        for raw in text.splitlines():
            if mark not in raw or (match := _REQUEST_ID.search(raw)) is None or match[1] not in ids:
                continue
            if (line := read_line(raw)) is not None and line["event"] == event:
                key = line["run"], cast(str, line.get("req", ""))
                if key in keys:
                    yield key, line


def _in_time(newest_first: list[tuple[str, str]]) -> list[str]:
    return [text for _, text in sorted(reversed(newest_first), key=lambda item: item[0]) if text]


def _left_crashes(folder: Path, unread: _Unread) -> list[dict[str, object]]:
    """The crashes no later start has turned into a line yet (`_CrashFile`); the files stay."""
    found: list[dict[str, object]] = []
    crashes = [(run, path, fields) for run, path in _crash_files(folder)
               if (fields := _crash_fields(path)) is not None]
    stopped = _runs(folder, unread)[1] if crashes else set[str]()
    for run, path, fields in crashes:
        try:
            moment = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        except FileNotFoundError:
            continue  # A start has turned it into a line since.
        if run in stopped:
            continue
        line = {"t": _stamp(moment), "run": run,
                "event": "crash", "level": "fault", "last_run": run, **fields}
        kept = read_line(json.dumps(line).encode())
        if kept is not None:
            found.append(kept)
    return found


# The faults a person sees -----------------------------------------------------------------------
FAULTS: Final = 50
"""How many faults `faults` lists."""
PLACE_WORK: Final[Mapping[Place, Work]] = {
    **dict.fromkeys((Place.START, Place.ADDRESS_RECORD, Place.CONSOLE_FILES),
                    "start"),
    **dict.fromkeys((Place.BEFORE_DRAIN, Place.BEFORE_CLOSE, Place.FILE_CLOSE), "stop"),
    **dict.fromkeys((Place.ADD_PAUSED, Place.ADD_SET_ASIDE, Place.COLD_FINALIZE,
                     Place.DELIVERED_MESSAGES, Place.HELD_ITEMS, Place.JUDGE_MEMBER,
                     Place.SCOPE), "add"),
    **dict.fromkeys((Place.ADD_FORGETS, Place.CHAT_FORGET, Place.FORGET, Place.FORGET_DEPENDENTS,
                     Place.FORGET_INTENT_SWEEP, Place.FORGET_RECHECK, Place.SEARCH_FORGETS,
                     Place.SWEEP_PLAN, Place.VALUE_SWEEP), "forget"),
    **dict.fromkeys((Place.MEMORY_SOURCES_SWEEP, Place.PLACE_MODELS_SWEEP,
                     Place.PRIVACY_REMOVAL, Place.SUBJECT_PHOTOS_SWEEP), "cleanup"),
    **dict.fromkeys((Place.HISTORY_GENERATION, Place.MEMORY_SOURCES, Place.PRIVATE_VALUES_READ),
                    "read"),
    Place.IMPORT: "import", Place.LOCAL_MODEL: "local_model", Place.SOURCE_LABELS: "add",
    Place.SPEND_READ: "settings", Place.SPEND_WRITE: "settings",
    Place.PHONE: "phone", Place.SETTING_CHANGE: "settings", Place.TRAY: "tray",
    Place.CLOUD: "cloud", Place.ADD_OVERTAKEN: "add",
    Place.PLACES: "places", Place.PLACE_MODELS: "places", Place.USER_DELETION: "delete_user",
}
"""What each `Place` belongs to for a person; any other is ``other``."""
_FAULT: Final = b'"level":"fault"'
_READY: Final = b'"phase":"providers_ready"'
_REQUEST_ID: Final = re.compile(rb'"req":"(\w+)"')
_UNUSABLE: Final = frozenset({"schema_invalid", *get_args(ProviderSchemaReason.__value__)})
_START_REASONS: Final = frozenset({"port_in_use", "settings_not_saved", "workspace_locked"})
"""The codes that say to a person why a start was refused. Any other one names the input that
was refused, and its words are about a request; the command that started the service said more."""
_COPY_REASONS: Final = frozenset(
    code for code in ERROR_CODES if code.startswith("cloud_folder_"))
"""The codes that name the folder or the server of the cloud copy. Beside one, the number that the
system gave would be read as one of the memory's own disk and files."""


class Fault(TypedDict):
    """A fault as a person is told of it."""

    id: str
    """What its lines carry in a report: the id of the request, else that of the run."""
    at_ms: int
    times: int
    """How many alike it stands for."""
    work: Work
    """What was being done."""
    tool: str | None
    """The tool that asked, when a request of one began the work."""
    reasons: list[str]
    """The program's words of why, the likeliest cause first; none when it has no word for it."""
    later: NotRequired[Literal["providers_ready", "model_answered"]]
    """What later worked in this start or request. The fault stays in the list."""


def faults(data_dir: Path) -> list[Fault] | None:
    """The last `FAULTS` faults in the log of ``data_dir``, the newest first, also those of
    earlier runs and those that wait to be written; None when there is no log. The lines of one
    request, or of one piece of work behind the answers, are one fault. Of those that a person
    reads the same words of, past `REPEAT_LINES` one stands for the earlier ones: a failure that
    comes back all day pushes no other out.

    Raises:
        OSError: When the log cannot be read.
    """
    folder = data_dir / LOG_FOLDER
    if not folder.is_dir() and not _log.held():
        return None
    found: list[Fault] = []
    of_request: dict[_RequestKey, Fault] = {}
    alike: dict[tuple[object, ...], list[Fault]] = {}
    remote: dict[int, set[str]] = {}
    calls: dict[_RequestKey, tuple[Fault, dict[str, object]]] = {}
    for line, passed in _failures_in(_texts(folder)):
        asked, work = cast(str, line.get("req", "")), _work(line)
        reasons = _reasons(line)
        key = line["run"], asked
        fault_ = of_request.get(key)
        if fault_ is None:
            times = cast(int, line.get("times", 1))
            same = alike.setdefault((work, line.get("tool"), *reasons), [])
            if len(same) > REPEAT_LINES:
                fault_ = same[-1]
                fault_["times"] += times
                fault_.pop("later", None)
            elif len(found) == FAULTS:
                break
            else:
                moment = datetime.fromisoformat(cast(str, line["t"]))
                fault_ = Fault(
                    id=asked or cast(str, line.get("last_run", line["run"])),
                    at_ms=round(moment.timestamp() * 1000), times=times,
                    work=work, tool=None, reasons=[])
                found.append(fault_)
                same.append(fault_)
                if passed and times == 1:
                    fault_["later"] = "providers_ready"
                elif (asked and times == 1 and line["event"] == "model_call" and "order" in line
                      and line.get("provider") not in (None, OTHER)
                      and line.get("call") not in (None, OTHER)
                      and (line.get("model") not in (None, OTHER) or "model_no" in line)):
                    calls[key] = fault_, line
            if asked:
                of_request[key] = fault_
        elif fault_["work"] == "other" or fault_["work"] == "model" and work != "other":
            fault_["work"] = work
        if line.get("provider") not in (None, "local"):
            remote.setdefault(id(fault_), set()).update(reasons)
        fault_["reasons"] = list(dict.fromkeys([*fault_["reasons"], *reasons]))
    # A request can quote a local failure without naming the program. Keep the provider
    # reason too if a separate remote call reported it, in either order.
    for fault_ in found:
        reasons = fault_["reasons"]
        for why, program in PROGRAM_FAILURES.items():
            if program in reasons and why in reasons and why not in remote.get(id(fault_), ()):
                fault_["reasons"] = list(dict.fromkeys(
                    program if reason == why else reason for reason in fault_["reasons"]))
    # What began a fault is said by the line of the request, which may be none itself.
    for key, line in _related(_texts(folder), of_request, "request"):
        fault_ = of_request[key]
        if fault_["id"] == key[1]:
            fault_["work"], fault_["tool"] = _work(line), cast(str | None, line.get("tool"))
    # Cancellation is also an info line. Only a later answer to this kind of call counts.
    for key, line in _related(_texts(folder, "calls", unread={}), calls, "model_call"):
        fault_, failed = calls[key]
        if (line["level"] == "info" and "code" not in line
                and cast(int, line.get("order", 0)) > cast(int, failed["order"])
                and all(line.get(name) == failed.get(name)
                        for name in ("provider", "model", "model_no", "call"))):
            if fault_["times"] == 1:
                fault_["later"] = "model_answered"
            del calls[key]
            if not calls:
                break
    # The line for many alike is written after their minute.
    return sorted(found, key=lambda one: one["at_ms"], reverse=True)


def _failures_in(texts: Iterable[bytes]) -> Iterator[tuple[dict[str, object], bool]]:
    """Each fault, newest first, and whether this start's provider checks later passed."""
    ready: dict[object, int] = {}
    for text in texts:
        if _FAULT not in text and _READY not in text:
            continue
        for raw in reversed(text.splitlines()):
            if _FAULT not in raw and _READY not in raw:
                continue
            if (line := read_line(raw)) is None:
                continue
            if line["level"] == "fault":
                yield line, (line.get("phase") == "providers_unavailable" and "order" in line
                             and ready.get(line["run"], 0) > cast(int, line["order"]))
            elif line["event"] == "phase" and line.get("phase") == "providers_ready":
                ready[line["run"]] = max(ready.get(line["run"], 0), cast(int, line.get("order", 0)))


def _work(line: Mapping[str, object]) -> Work:
    """What the service was doing when it wrote a line."""
    if line["event"] == "request":
        route = cast(str, line.get("route", ""))
        family = next((name for name in ("/console/api/", "/memory/", "/agent/")
                       if f"{route}/".startswith(name)), "/")
        name = route.removeprefix(family)
        return ROUTE_WORK.get(name) or ROUTE_WORK.get(name.partition("/")[0]) or "other"
    if "place" in line:
        return PLACE_WORK.get(cast(Place, line["place"]), "other")
    return EVENT_WORK.get(cast(str, line.get("phase", line["event"])), "other")


def _reasons(line: Mapping[str, object]) -> list[str]:
    """The words of a fault's line for its cause: of the innermost failure first, since an outer
    one often only says that something within it failed."""
    if line["event"] == "crash":
        return ["crashed"]
    if line.get("place") == Place.SPEND_READ:
        return ["spend_reset"]
    if line.get("place") == Place.SPEND_WRITE:
        return ["spend_unsaved"]
    if "refusals" in line:
        return ["reply_unusable"]
    entries = [line, *cast(list[dict[str, object]], line.get("causes", []))]
    if line.get("phase") == "providers_unavailable":
        if isinstance(reason := line.get("reason"), str) and reason != OTHER:
            return [reason]
        status = line.get("provider_status")
        code = cast(str, line.get("code", "")) if status is None else f"http_{status}"
        return [told_failure(code, here=line.get("provider") == "local",
                             causes=(str(entry.get("why", "")) for entry in entries))]
    words: list[object] = []
    starting = line.get("place") == Place.START
    if own := (_START_REASONS if starting else _COPY_REASONS).intersection(
            cast(str, entry.get("inner", "")) for entry in entries):
        return sorted(own)
    for entry in reversed(entries):
        answer, code = entry.get("provider_error"), entry.get("inner")
        if line.get("provider") == "local" and isinstance(answer, str):
            answer = PROGRAM_FAILURES.get(answer, answer)
        words.extend((
            "reply_unusable" if answer in _UNUSABLE else answer,
            _SYSTEM_REASONS.get(cast(int, entry.get("errno"))),
            "store_damaged" if names_damage(cast(int | None, entry.get("sqlite"))) else
            fault_of_numbers(cast(int | None, entry.get("errno")),
                             cast(int | None, entry.get("sqlite"))),
            "too_slow" if entry.get("why") == TimeoutError.__name__ else None,
            "start_refused" if starting and code not in (None, "service_unhealthy") else code))
    if "why" not in line:
        words.append(line.get("code"))
    # It is what an answer says of any failure within, so it names none.
    return [word for word in words if isinstance(word, str) and word != "service_unhealthy"]


__all__ = [
    "FIELDS", "ISSUES_URL", "LOG_FOLDER", "STAGES", "STEPS", "UNDECLARED", "Asked", "Askers",
    "Fault", "LogId", "Place", "Request", "add_done", "add_paused", "add_set_aside", "asking",
    "changed_beyond", "configured", "fault", "faults", "hidden", "hold_store", "installed",
    "is_log_file", "judge_member_unavailable", "model_call", "not_done", "open_folder", "phase",
    "providers_unavailable", "read_line", "report", "report_name", "request", "served", "serving",
    "setting_changed", "still_opening", "stop_blocked", "stopped", "work", "work_waited",
    "working",
]
