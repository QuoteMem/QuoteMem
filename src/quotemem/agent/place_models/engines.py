"""The reconstruction engines: what turns a folder of photos into one GLB on this computer.

Every engine runs locally; none sends a photo anywhere. macOS uses Apple's Object Capture
through the app's own helper program (`ObjectCapture`, ``packaging/macos/photo3d``). Windows
and Linux use COLMAP and OpenMVS on the CPU (``place_models.colmap``), which the user
downloads once (`Installable`). `platform_engine` picks the one for this computer.

An engine reports its state (`EngineState`), runs one job (`Engine.run`) into a private
work folder and returns the GLB it wrote there, calling ``progress`` with a stage and a
monotone percent and stopping within about a second when ``cancel`` is set. A failure is an
`EngineError` whose code is one of `JOB_ERRORS`.
"""

from __future__ import annotations

import importlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import IO, Final, Protocol, cast

from quotemem.agent.place_models.kinds import EngineStatus, HelperEvent, InputKind, InstallError
from quotemem.core.settings_table import child_environment

__all__ = [
    "DETAILS", "HELPER_ENV", "INSTALL_ERROR_KINDS", "JOB_ERRORS", "Converter", "Detail",
    "DownloadItem", "Engine", "EngineError", "Notes",
    "EngineState", "Installable", "ObjectCapture", "Progress", "Stage", "Unsupported",
    "platform_engine",
]

HELPER_ENV: Final = "QUOTEMEM_PHOTO3D_HELPER"
BASIC_INPUT_TYPES: Final = frozenset({InputKind.PHOTO, InputKind.GLB})
"""Names the Object Capture helper program instead of the one inside QuoteMem.app."""
HELPER_NAME: Final = "quotemem-photo3d"
RUN_SECONDS: Final = 4 * 3600
"""The longest one reconstruction may run before it fails with ``timeout``."""
STOP_SECONDS: Final = 5.0


class Detail(StrEnum):
    PREVIEW = "preview"
    REDUCED = "reduced"
    MEDIUM = "medium"
    FULL = "full"


DETAILS: Final = tuple(Detail)


class Stage(StrEnum):
    PREPARING = "preparing"
    EXTRACTING = "extracting"
    MATCHING = "matching"
    RECONSTRUCTING = "reconstructing"
    TEXTURING = "texturing"
    CONVERTING = "converting"
    SAVING = "saving"


JOB_ERRORS: Final = frozenset({
    "reconstruction_failed", "insufficient_memory", "disk_full", "helper_crashed",
    "helper_missing", "interrupted", "timeout", "model_too_large", "model_invalid",
    "photos_gone", "place_gone", "engine_not_ready", "too_few_photos", "cancelled",
    "matching_failed", "densify_failed", "mesh_failed", "texture_failed",
})
"""The stable ``error.code`` values of a failed job (the console contract, section 6)."""
INSTALL_ERROR_KINDS: Final = frozenset(InstallError)
"""The codes of a failed engine download (``Engine.reason`` after ``download_failed``)."""


class EngineError(Exception):
    """A reconstruction that could not finish; ``code`` is one of `JOB_ERRORS`."""

    def __init__(self, code: str, message: str, *,
                 detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code if code in JOB_ERRORS | INSTALL_ERROR_KINDS else "reconstruction_failed"
        self.detail = detail
        """What service.log keeps of the cause (tool, exit code, cleaned log lines)."""


type Notes = Callable[[dict[str, object]], None]


type Progress = Callable[[Stage, float, float | None], None]
"""Reports a stage, a percent (0 to 100, never falling within one run) and the seconds left."""


@dataclass(frozen=True, slots=True)
class DownloadItem:
    name: str
    bytes: int
    source: str
    """The host it comes from, such as ``github.com``."""
    url: str = ""
    """Its official address, for a user who downloads it by hand (`Installable.add_file`)."""


@dataclass(frozen=True, slots=True)
class EngineState:
    """What the console shows of the engine (contract ``Engine``)."""

    id: str | None
    state: str
    """``ready``, ``needs_download``, ``downloading``, ``verifying``, ``download_failed`` or
    ``unsupported``."""
    reason: str | None = None
    percent: float | None = None
    download: tuple[DownloadItem, ...] = ()
    memory_bytes: int | None = None
    min_memory_bytes: int = 0
    details: tuple[Detail, ...] = DETAILS
    version: str = ""
    received_bytes: int | None = None
    """Bytes of the download on disk so far, partial files included."""
    bytes_per_second: float | None = None
    """The download's recent rate while it runs."""
    retry_in: float | None = None
    """Seconds until the download is tried again, while no source answers."""
    metric: bool = False
    """Whether a model's units are metres; without depth data photos give no true scale."""
    inputs: frozenset[str] = BASIC_INPUT_TYPES
    """What it takes: ``photo`` (JPEG, PNG, WebP), ``heic``, ``video``, and model files to
    import, ``glb`` (everywhere) and ``usdz``."""
    min_glibc: str | None = None
    """The required version when this Linux cannot run the engine."""

    @property
    def ready(self) -> bool:
        return self.state == EngineStatus.READY

    def public(self) -> dict[str, object]:
        """The contract's ``Engine`` object."""
        download = None if not self.download else {
            "bytes": sum(item.bytes for item in self.download),
            "items": [{"name": item.name, "bytes": item.bytes, "source": item.source,
                       "url": item.url} for item in self.download],
            "received_bytes": self.received_bytes, "bytes_per_second": self.bytes_per_second,
            "retry_in": self.retry_in}
        return {"id": self.id, "state": self.state, "reason": self.reason,
                **({"min_glibc": self.min_glibc} if self.min_glibc else {}),
                "percent": self.percent, "download": download, "inputs": sorted(self.inputs),
                "memory_bytes": self.memory_bytes, "min_memory_bytes": self.min_memory_bytes}


class Engine(Protocol):
    """One local reconstruction engine."""

    @property
    def id(self) -> str | None:
        """``object_capture``, ``colmap_openmvs``, or None when this computer has none."""
        ...

    def state(self) -> EngineState:
        """Whether it can run now, and why not."""
        ...

    def run(self, photos: Sequence[Path], work: Path, detail: Detail, progress: Progress,
            cancel: threading.Event, notes: Notes | None = None) -> Path:
        """Reconstruct ``photos`` inside ``work`` and return the GLB written there. They are
        oriented JPEGs without metadata, plus HEIC photos and videos (``.mov``, ``.mp4``) when
        the engine's `EngineState.inputs` take them, all in one folder. ``notes`` receives
        facts worth keeping with the job (``{"frames": {"kept": n, ...}}``).

        Raises:
            EngineError: the job fails with its code; ``cancelled`` after ``cancel``.
        """
        ...


class Converter(Protocol):
    """An engine that also reads HEIC photos, videos and USDZ models (Object Capture)."""

    def probe(self, path: Path) -> dict[str, object]:
        """What a HEIC photo, video or USDZ holds (the helper's ``probe`` event).

        Raises:
            EngineError: ``model_invalid`` for a file it cannot read.
        """
        ...

    def convert(self, usdz: Path, work: Path, cancel: threading.Event) -> Path:
        """A USDZ as a GLB inside ``work``."""
        ...

    def strip(self, source: Path, destination: Path) -> None:
        """Write a HEIC photo or a video again without its location data (GPS, ISO 6709)
        and camera identifiers, keeping what reconstruction reads (depth, gravity).

        Raises:
            EngineError: ``model_invalid`` when it cannot.
        """
        ...


class Installable(Engine, Protocol):
    """An engine the user downloads once (Windows and Linux)."""

    def install(self, progress: Callable[[str, float], None], cancel: threading.Event) -> None:
        """Download and verify the engine; ``progress(state, percent)`` with state
        ``downloading`` or ``verifying``.

        Raises:
            EngineError: ``network``, ``checksum``, ``disk_full`` or ``cancelled`` as its
                code (a partial download is kept and resumed by the next call).
        """
        ...

    def add_file(self, path: Path) -> str:
        """Take a file the user downloaded by hand (one of `EngineState.download`) when its
        size and SHA-256 match the pin; copy it privately into the engine's folder and return
        its name.

        Raises:
            EngineError: ``checksum`` when it matches no pin.
        """
        ...


@dataclass(frozen=True, slots=True)
class Unsupported:
    """This computer has no engine; `state` says why."""

    reason: str
    id: str | None = None

    def state(self) -> EngineState:
        return EngineState(id=self.id, state="unsupported", reason=self.reason)

    def run(self, photos: Sequence[Path], work: Path, detail: Detail, progress: Progress,
            cancel: threading.Event, notes: Notes | None = None) -> Path:
        raise EngineError("engine_not_ready", "This computer cannot build models")


# Object Capture ----------------------------------------------------------------------------
HELPER_CODES: Final[dict[str, str]] = {
    "invalid_input": "reconstruction_failed", "too_few_photos": "too_few_photos",
    "reconstruction_failed": "reconstruction_failed",
    "insufficient_memory": "insufficient_memory", "conversion_failed": "model_invalid",
    "model_too_large": "model_too_large", "unsupported": "engine_not_ready",
    "cancelled": "cancelled",
}
"""Each helper failure code and the job error it becomes."""
STAGE_START: Final[dict[str, tuple[Stage, float, None]]] = {
    Stage.CONVERTING: (Stage.CONVERTING, 90.0, None),
    Stage.EXTRACTING: (Stage.EXTRACTING, 5.0, None)}
"""Where a helper's ``stage`` line puts the job."""
MAC_INPUT_TYPES: Final = frozenset(InputKind) - {InputKind.IMAGE, InputKind.MODEL}
MAC_PLATFORM: Final = "darwin"
EVENT_FIELD: Final = "event"
FRAME_FIELDS: Final = frozenset({"kept", "dropped_blur", "dropped_duplicate", "videos"})
STAGE_SPAN: Final[dict[str, tuple[float, float]]] = {
    "extracting": (5.0, 10.0), "reconstructing": (10.0, 90.0), "converting": (90.0, 97.0)}


def helper_path() -> Path:
    """The helper: `HELPER_ENV`, else ``Contents/Resources/photo3d`` beside the app's
    Python (``Contents/Resources/python/bin/python3``)."""
    named = os.environ.get(HELPER_ENV)
    if named:
        return Path(named)
    return Path(sys.executable).resolve().parents[2] / "photo3d" / HELPER_NAME


def _macos_version() -> tuple[int, ...]:
    release = platform.mac_ver()[0]
    return tuple(int(part) for part in release.split(".") if part.isdecimal())


def _check_line(helper: Path) -> dict[str, object]:
    done = subprocess.run([str(helper), "--check"], capture_output=True, timeout=30,
                          check=False, stdin=subprocess.DEVNULL,
                          env=child_environment())
    line = done.stdout.decode("utf-8", "replace").strip().splitlines()
    parsed = cast(object, json.loads(line[-1])) if line else None
    if done.returncode != 0 or not isinstance(parsed, dict):
        raise OSError("the helper's check failed")
    return cast(dict[str, object], parsed)


@dataclass(slots=True)
class ObjectCapture:
    """Apple Object Capture through ``quotemem-photo3d`` (macOS 12+, Apple silicon)."""

    helper: Path = field(default_factory=helper_path)
    id: str | None = "object_capture"
    _checked: EngineState | None = None

    def state(self) -> EngineState:
        if self._checked is None:
            self._checked = self._probe()
        return self._checked

    def _probe(self) -> EngineState:
        if sys.platform != MAC_PLATFORM:
            return EngineState(id=self.id, state="unsupported", reason="not_macos")
        if _macos_version() < (12,):
            return EngineState(id=self.id, state="unsupported", reason="macos_too_old")
        if not self.helper.is_file():
            return EngineState(id=self.id, state="unsupported", reason="helper_missing")
        try:
            answer = _check_line(self.helper)
        except (OSError, ValueError, subprocess.SubprocessError):
            return EngineState(id=self.id, state="unsupported", reason="helper_missing")
        if answer.get("supported") is not True:
            reason = answer.get("reason")
            return EngineState(id=self.id, state="unsupported", reason=str(
                reason if reason in ("macos_too_old", "unsupported_hardware")
                else "unsupported_hardware"))
        return EngineState(id=self.id, state="ready", version=str(answer.get("os", "")),
                           inputs=MAC_INPUT_TYPES)

    def run(self, photos: Sequence[Path], work: Path, detail: Detail, progress: Progress,
            cancel: threading.Event, notes: Notes | None = None) -> Path:
        output = work / "model.glb"
        command = [str(self.helper), "--input", str(photos[0].parent), "--output", str(output),
                   "--detail", str(detail), "--work", str(work), "--no-object-masking"]
        run_helper(command, progress, cancel, notes=notes)
        if not output.is_file():
            raise EngineError("model_invalid", "The engine wrote no model")
        return output

    def probe(self, path: Path) -> dict[str, object]:
        found = self._line([str(self.helper), "--probe", str(path)], 60)
        if found.get(EVENT_FIELD) != HelperEvent.PROBE:
            raise EngineError("model_invalid", "The file cannot be read")
        return found

    def strip(self, source: Path, destination: Path) -> None:
        found = self._line([str(self.helper), "--strip", str(source), str(destination)], 600)
        if found.get(EVENT_FIELD) != HelperEvent.STRIPPED or not destination.is_file():
            raise EngineError("model_invalid", "The file's location data could not be removed")

    def _line(self, command: list[str], seconds: float) -> dict[str, object]:
        """The last JSON line of a short helper call; ``{}`` when there is none."""
        try:
            done = subprocess.run(command, capture_output=True, timeout=seconds, check=False,
                                  stdin=subprocess.DEVNULL, env=child_environment())
            lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
            found = cast(object, json.loads(lines[-1])) if lines else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
        return cast(dict[str, object], found) if isinstance(found, dict) else {}

    def convert(self, usdz: Path, work: Path, cancel: threading.Event) -> Path:
        output = work / "model.glb"
        run_helper([str(self.helper), "--from-usdz", str(usdz), "--output", str(output)],
                   lambda _stage, _percent, _eta: None, cancel)
        if not output.is_file():
            raise EngineError("model_invalid", "The model could not be converted")
        return output


def _events(stream: IO[bytes]) -> Iterator[dict[str, object]]:
    for raw in stream:
        try:
            event = cast(object, json.loads(raw))
        except ValueError:
            continue
        if isinstance(event, dict):
            yield cast(dict[str, object], event)


def _percent(event: dict[str, object]) -> tuple[Stage, float, float | None] | None:
    kind, stage = event.get(EVENT_FIELD), event.get("stage")
    if kind == HelperEvent.STAGE and stage in STAGE_START:
        return STAGE_START[cast(str, stage)]
    fraction, eta = event.get("fraction"), event.get("eta_s")
    if kind != HelperEvent.PROGRESS or not isinstance(fraction, int | float):
        return None
    named = Stage.EXTRACTING if stage == Stage.EXTRACTING else Stage.RECONSTRUCTING
    low, high = STAGE_SPAN[str(named)]
    share = min(1.0, max(0.0, float(fraction)))
    return (named, low + (high - low) * share,
            float(eta) if isinstance(eta, int | float) else None)


def _failure(event: dict[str, object]) -> EngineError:
    code = event.get("code")
    mapped = HELPER_CODES.get(code if isinstance(code, str) else "", "reconstruction_failed")
    message = event.get("message")
    return EngineError(mapped, message if isinstance(message, str) and len(message) < 300
                       else "The engine could not build a model")


def _watch(process: subprocess.Popen[bytes], cancel: threading.Event,
           ended: threading.Event, deadline: float) -> None:
    """Stop the helper when the job is cancelled or runs past its deadline."""
    while not ended.wait(0.2):
        if cancel.is_set() or time.monotonic() > deadline:
            process.terminate()
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
            return


def run_helper(command: Sequence[str], progress: Progress, cancel: threading.Event,
               *, seconds: float = RUN_SECONDS, notes: Notes | None = None) -> None:
    """Run a JSON-lines helper (the Object Capture protocol) to its end.

    Raises:
        EngineError: its failure, ``cancelled``, ``timeout`` or ``helper_crashed``.
    """
    try:
        process = subprocess.Popen(list(command), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   env=child_environment())
    except OSError as error:
        raise EngineError("helper_missing", "The engine program cannot start") from error
    deadline, ended = time.monotonic() + seconds, threading.Event()
    watcher = threading.Thread(target=_watch, args=(process, cancel, ended, deadline),
                               daemon=True, name="photo3d-watch")
    watcher.start()
    failure = _follow(process, progress, notes)
    process.wait()
    ended.set()
    watcher.join()
    _finish(process.returncode, failure, cancel, deadline)


def _frames(event: dict[str, object]) -> dict[str, object]:
    return {"frames": {key: value for key, value in event.items()
                       if key in FRAME_FIELDS
                       and isinstance(value, int)}}


def _follow(process: subprocess.Popen[bytes], progress: Progress,
            notes: Notes | None) -> EngineError | None:
    assert process.stdout is not None
    failure: EngineError | None = None
    highest = 0.0
    for event in _events(process.stdout):
        if event.get(EVENT_FIELD) == HelperEvent.FAILED:
            failure = _failure(event)
            continue
        if event.get(EVENT_FIELD) == HelperEvent.FRAMES and notes is not None:
            notes(_frames(event))
        reported = _percent(event)
        if reported is not None and reported[1] >= highest:
            highest = reported[1]
            progress(*reported)
    return failure


def _finish(code: int, failure: EngineError | None, cancel: threading.Event,
            deadline: float) -> None:
    if cancel.is_set():
        raise EngineError("cancelled", "Cancelled")
    if time.monotonic() > deadline:
        raise EngineError("timeout", "The reconstruction took too long")
    if failure is not None:
        raise failure
    if code != 0:
        raise EngineError("helper_crashed", "The engine stopped unexpectedly")


# Choice -----------------------------------------------------------------------------------
type EngineFactory = Callable[[Path], Engine]


def _colmap(data_dir: Path) -> Engine:
    try:
        module = importlib.import_module("quotemem.agent.place_models.colmap")
    except ImportError:
        return Unsupported("unsupported_platform", "colmap_openmvs")
    return cast(EngineFactory, module.engine)(data_dir)


def platform_engine(data_dir: Path) -> Engine:
    """This computer's engine: Object Capture on macOS, COLMAP + OpenMVS elsewhere."""
    if sys.platform == MAC_PLATFORM:
        return ObjectCapture()
    return _colmap(data_dir)
