"""The fixed values of the place-model protocol: job and engine states, helper events, inputs."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

__all__ = [
    "ACTIVE_STATES", "DOWNLOAD_STATES", "FINISHED_STATES", "OFFER_STATES", "EngineStatus",
    "HelperEvent", "InputKind", "InstallError", "JobState",
]


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_STATES: Final = frozenset({JobState.QUEUED, JobState.RUNNING})
FINISHED_STATES: Final = frozenset({JobState.DONE, JobState.FAILED, JobState.CANCELLED})


class EngineStatus(StrEnum):
    READY = "ready"
    NEEDS_DOWNLOAD = "needs_download"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    DOWNLOAD_FAILED = "download_failed"
    UNSUPPORTED = "unsupported"


DOWNLOAD_STATES: Final = frozenset({EngineStatus.DOWNLOADING, EngineStatus.VERIFYING})
OFFER_STATES: Final = frozenset({EngineStatus.NEEDS_DOWNLOAD, EngineStatus.DOWNLOAD_FAILED})


class InstallError(StrEnum):
    """Why an engine download failed (``Engine.reason`` after ``download_failed``)."""

    NETWORK = "network"
    CHECKSUM = "checksum"
    DISK_FULL = "disk_full"
    CANCELLED = "cancelled"


class HelperEvent(StrEnum):
    """The ``event`` of each line the Object Capture helper prints."""

    CAPABILITY = "capability"
    STARTED = "started"
    PROGRESS = "progress"
    STAGE = "stage"
    WARNING = "warning"
    FRAMES = "frames"
    DONE = "done"
    FAILED = "failed"
    PROBE = "probe"
    STRIPPED = "stripped"


class InputKind(StrEnum):
    """What an engine takes (`EngineState.inputs`) and what a probe found."""

    PHOTO = "photo"
    HEIC = "heic"
    VIDEO = "video"
    GLB = "glb"
    USDZ = "usdz"
    IMAGE = "image"
    MODEL = "model"
