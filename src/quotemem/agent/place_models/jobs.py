"""The queue of place-model builds: one at a time, cancellable, safe across restarts.

A job is ``queued`` → ``running`` → ``done``, ``failed`` (with a stable code) or
``cancelled``. The queue lives in the sealed file (`ModelVault`), so a restart finds it:
``queued`` jobs run in order, a ``running`` one is queued again from the start (no engine can
resume) unless it was already interrupted twice (then ``failed``/``interrupted``), and finished
jobs stay as they are for `KEEP_DAYS`.

Each run gets a private work folder (`work_root`/<job id>, 0700) holding the photos as plain
JPEGs for the engine and its output; the folder is removed when the run ends, however it
ends, and every leftover folder is removed at start.
"""

from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Final, cast

from quotemem.agent.place_models.engines import Converter, Detail, Engine, EngineError, Stage
from quotemem.agent.place_models.kinds import ACTIVE_STATES, JobState
from quotemem.agent.place_models.media import bounds, memory_jpeg
from quotemem.agent.place_models.vault import (
    MEMORY,
    MODEL,
    CaptureInput,
    ModelVault,
    VaultError,
)
from quotemem.core import service_log
from quotemem.core.platform_files import ensure_private_directory

__all__ = ["IMPORTED", "KEEP_DAYS", "MAX_RESTARTS", "JobHooks", "ModelJobs", "public_job",
           "work_root"]

CANCELLED_CODE: Final = "cancelled"
IMPORTED: Final = "imported"
"""A job's method when it imports a model file rather than reconstructing one."""
KEEP_DAYS: Final = 7
STOP_WAIT_S: Final = 15.0
"""How long stopping the service waits for a running build's engine to be killed."""
CANCEL_WAIT_S: Final = 15.0
"""How long a cancel waits for the running engine to stop (it stops within about a second;
one that does not is killed after five)."""
MAX_RESTARTS: Final = 2
SAVE_EVERY_S: Final = 1.0
WORK_DIR: Final = Path("console") / "place_models.work"
_ABORT_REASONS: Final = {"photos_gone": "A photo of this set was removed or forgotten",
                         "place_gone": "The place was removed"}


def work_root(data_dir: Path) -> Path:
    """Where each run's private work folder is made."""
    return data_dir / WORK_DIR


def _iso(ms: object) -> str | None:
    if not isinstance(ms, int):
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms / 1000)) + f".{ms % 1000:03d}Z"


def public_job(body: dict[str, object]) -> dict[str, object]:
    """The contract's ``Job`` object."""
    hidden = {"created_ms", "started_ms", "finished_ms", "placement"}
    view = {key: value for key, value in body.items() if key not in hidden}
    view.update(created_at=_iso(body.get("created_ms")),
                started_at=_iso(body.get("started_ms")),
                finished_at=_iso(body.get("finished_ms")))
    return view


@dataclass(frozen=True, slots=True)
class JobHooks:
    """What a run reads outside the place-model file."""

    engine: Callable[[], Engine]
    memory_photo: Callable[[str, str], bytes | None]
    """A shown memory photo's picture (user, id), or None when it is gone or not shown."""
    place_exists: Callable[[str], bool]
    version: str = ""
    log: Callable[[dict[str, object]], None] = lambda _event: None


@dataclass(slots=True)
class _Run:
    user: str
    body: dict[str, object]
    cancel: threading.Event = field(default_factory=threading.Event)
    saved: float = 0.0
    abort_code: str | None = None
    """Why the run was stopped when not by the user (``photos_gone``, ``place_gone``)."""
    shutdown: bool = False
    """Stopped because the service stops: the job is queued again, as a restart would."""


class _Failed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ModelJobs:
    """The worker thread over the jobs in ``vault``."""

    def __init__(self, vault: ModelVault, data_dir: Path, hooks: JobHooks) -> None:
        self.vault = vault
        self.root = work_root(data_dir)
        self.hooks = hooks
        self._wake = threading.Condition()
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._running: _Run | None = None
        self._askers = service_log.Askers()

    # Lifecycle --------------------------------------------------------------------------
    def start(self) -> None:
        """Recover interrupted jobs and start the worker."""
        self.recover()
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="place-models", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = STOP_WAIT_S) -> None:
        """Take no new job and stop the running one: its engine is killed, its work folder
        removed, and the job queued again (as a restart would), or ``interrupted`` once it
        was interrupted too often."""
        with self._wake:
            self._stopping = True
            if self._running is not None:
                self._running.shutdown = True
                self._running.cancel.set()
            self._wake.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)

    def recover(self) -> None:
        """Queue interrupted runs again, drop old finished jobs and leftover work folders."""
        shutil.rmtree(self.root, ignore_errors=True)
        if not self.vault.exists():
            return
        for user, body in self.vault.jobs():
            if body.get("state") == JobState.RUNNING:
                self.vault.put_job(user, cast(str, body["job_id"]), self._requeued(body))
        self.vault.drop_finished(self.vault.clock_ms() - KEEP_DAYS * 86_400_000)

    def _requeued(self, body: dict[str, object]) -> dict[str, object]:
        restarts = cast(int, body.get("restarts", 0)) + 1
        if restarts > MAX_RESTARTS:
            return {**body, "state": "failed", "stage": None, "finished_ms":
                    self.vault.clock_ms(), "error": {
                        "code": "interrupted",
                        "message": "The build was interrupted too often; start it again"}}
        return {**body, "state": "queued", "stage": None, "percent": 0.0, "eta_s": None,
                "restarts": restarts, "started_ms": None}

    # Requests ---------------------------------------------------------------------------
    def submit(self, user: str, body: dict[str, object]) -> dict[str, object]:
        """Queue a job (the service refuses new builds once it stops, `PlaceModels`)."""
        job = cast(str, body["job_id"])
        self._askers.of(job, service_log.asking())
        self.vault.put_job(user, job, body, insert=True)
        with self._wake:
            self._wake.notify_all()
        return body

    def cancel(self, user: str, job: str) -> dict[str, object]:
        """Cancel a queued job now, or ask the running one to stop.

        Raises:
            VaultError: ``job_not_found``; ``job_finished`` when it already ended.
        """
        with self._wake:
            body = self.vault.job(user, job)
            if body.get("state") not in ACTIVE_STATES:
                raise VaultError("job_finished", "This job has already finished",
                                 {"job": public_job(body)})
            running = self._running
            if running is not None and running.body["job_id"] == job:
                # Answer once the engine is stopped and the job says so (contract: cancel
                # answers ``cancelled``); the worker notifies when the run ends.
                running.cancel.set()
                self._wake.wait_for(lambda: self._running is not running, CANCEL_WAIT_S)
                return self.vault.job(user, job)
            body = {**body, "state": "cancelled", "stage": None,
                    "finished_ms": self.vault.clock_ms()}
            self.vault.put_job(user, job, body)
            return body

    def abort(self, user: str, job: str, code: str) -> None:
        """End a queued or running job as failed with ``code``; nothing it made is kept."""
        with self._wake:
            running = self._running
            if running is not None and running.body["job_id"] == job:
                running.abort_code = code
                running.cancel.set()
                return
            body = self.vault.job(user, job)
            if body.get("state") == JobState.QUEUED:
                self.vault.put_job(user, job, {
                    **body, "state": JobState.FAILED, "stage": None,
                    "finished_ms": self.vault.clock_ms(), "error": {
                        "code": code,
                        "message": _ABORT_REASONS.get(code, "The build was stopped")}})

    # Worker -----------------------------------------------------------------------------
    def _next(self) -> _Run | None:
        for user, body in self.vault.jobs():
            if body.get("state") == JobState.QUEUED:
                return _Run(user, body)
        return None

    def _loop(self) -> None:
        while True:
            with self._wake:
                run = None if self._stopping else self._next()
                while run is None and not self._stopping:
                    self._wake.wait(5.0)
                    run = self._next()
                if self._stopping:
                    return
                assert run is not None
                self._running = run
            try:
                with service_log.working(self._askers.of(cast(str, run.body["job_id"]))):
                    self._execute(run)
            finally:
                with self._wake:
                    self._running = None
                    self._wake.notify_all()

    def _save(self, run: _Run, **changes: object) -> None:
        """Save the run's job; a job deleted meanwhile (with its photo set, place or user)
        is never written again, and its run stops."""
        run.body = {**run.body, **changes}
        run.saved = time.monotonic()
        if not self.vault.put_job(run.user, cast(str, run.body["job_id"]), run.body):
            run.cancel.set()

    def _progress(self, run: _Run, stage: Stage, percent: float, eta: float | None) -> None:
        withdrawn = eta is None and run.body.get("eta_s") is not None
        if (not withdrawn and stage == run.body.get("stage")
                and time.monotonic() - run.saved < SAVE_EVERY_S):
            return
        self._save(run, stage=str(stage), eta_s=eta,
                   percent=round(max(percent, cast(float, run.body.get("percent") or 0)), 1))

    def _execute(self, run: _Run) -> None:
        started = time.monotonic()
        self._save(run, state="running", stage=str(Stage.PREPARING), percent=0.0,
                   started_ms=self.vault.clock_ms(), error=None)
        work = self.root / cast(str, run.body["job_id"])
        detail: dict[str, object] | None = None
        failure: Exception | None = None
        try:
            try:
                model = self._build(run, work, started)
            finally:
                # The plain photos go before the job says it ended, however it ended.
                shutil.rmtree(work, ignore_errors=True)
        except (_Failed, EngineError, VaultError) as error:
            failure = error
            detail = error.detail if isinstance(error, EngineError) else None
            self._fail(run, error.code, str(error))
        except OSError as error:
            failure = error
            self._fail(run, "disk_full" if error.errno == 28 else "helper_crashed",
                       "The build stopped: the computer refused a file operation")
        else:
            self._save(run, state="done", stage=None, percent=100.0, eta_s=None,
                       model_id=model, finished_ms=self.vault.clock_ms())
        if run.body["state"] == JobState.FAILED and run.abort_code is None:
            service_log.fault(service_log.Place.PLACE_MODELS, failure, told=True)
        elif run.body["state"] == JobState.DONE:
            service_log.work(service_log.Place.PLACE_MODELS, done=1)
        self.hooks.log({"event": "place_model_job", "state": run.body["state"],
                        "code": cast(dict[str, object], run.body.get("error") or {}).get(
                            "code"), "photos": run.body.get("photos"),
                        "seconds": round(time.monotonic() - started, 1),
                        **({"cause": detail} if detail else {})})

    def _fail(self, run: _Run, code: str, message: str) -> None:
        if run.shutdown and run.abort_code is None:
            run.body = self._requeued(run.body)
            self.vault.put_job(run.user, cast(str, run.body["job_id"]), run.body)
            return
        state = self._ending(run, code)
        if run.abort_code is not None:
            code, message = run.abort_code, _ABORT_REASONS.get(run.abort_code, message)
        self._save(run, state=state, stage=None, eta_s=None,
                   finished_ms=self.vault.clock_ms(),
                   error=None if state == JobState.CANCELLED else {
                       "code": code, "message": message})

    @staticmethod
    def _ending(run: _Run, code: str) -> JobState:
        """Cancelled by the user, or failed (an abort is a failure with its own code)."""
        if run.abort_code is None and (code == CANCELLED_CODE or run.cancel.is_set()):
            return JobState.CANCELLED
        return JobState.FAILED

    def _photos(self, run: _Run, folder: Path) -> list[Path]:
        inputs = self.vault.inputs(run.user, cast(str, run.body["capture_id"]))
        paths: list[Path] = []
        for index, item in enumerate(inputs):
            if run.cancel.is_set():
                raise _Failed("cancelled", "Cancelled")
            path = folder / f"{index + 1:04d}{item.ext}"
            self._write(run.user, item, path)
            paths.append(path)
            self._progress(run, Stage.PREPARING, 5.0 * (index + 1) / len(inputs), None)
        return paths

    def _write(self, user: str, item: CaptureInput, path: Path) -> None:
        """One input as the engine reads it: memory photos as JPEG, uploads as stored."""
        if item.kind == MEMORY:
            picture = self.hooks.memory_photo(user, cast(str, item.ref))
            if picture is None:
                raise _Failed("photos_gone", "A photo of this set was removed or forgotten")
            path.write_bytes(memory_jpeg(picture))
        elif item.data is not None:
            path.write_bytes(item.data)
        else:
            self.vault.write_file(user, item.photo_id, path)

    def _check_sources(self, run: _Run) -> list[str]:
        place = cast(str, run.body["place"])
        if not self.hooks.place_exists(place):
            raise _Failed("place_gone", "The place was removed")
        refs = [cast(str, item.ref) for item in self.vault.inputs(
            run.user, cast(str, run.body["capture_id"])) if item.kind == MEMORY]
        if any(self.hooks.memory_photo(run.user, ref) is None for ref in refs):
            raise _Failed("photos_gone", "A photo of this set was removed or forgotten")
        return refs

    def _workspace(self, work: Path) -> Path:
        for folder in (self.root.parent, self.root, work, work / "photos"):
            ensure_private_directory(folder)
        return work / "photos"

    def _build(self, run: _Run, work: Path, started: float) -> str:
        if run.body.get("method") == IMPORTED:
            return self._import(run, work, started)
        engine = self.hooks.engine()
        if not engine.state().ready:
            raise _Failed("engine_not_ready", "The model engine is not ready on this computer")
        self._check_sources(run)
        photos = self._photos(run, self._workspace(work))
        output = engine.run(photos, work, Detail(cast(str, run.body["detail"])),
                            partial(self._progress, run), run.cancel,
                            notes=lambda facts: self._save(run, **facts))
        self._progress(run, Stage.SAVING, 97.0, None)
        state = engine.state()
        return self._store(run, output.read_bytes(), started, {
            "method": state.id, "engine_version": state.version, "metric": state.metric})

    def _import(self, run: _Run, work: Path, started: float) -> str:
        """A capture's one model file, converted to GLB if it is a USDZ (on the Mac)."""
        self._check_sources(run)
        files = [item for item in self.vault.inputs(run.user, cast(str, run.body["capture_id"]))
                 if item.kind == MODEL]
        if len(files) != 1:
            raise _Failed("model_invalid", "Import one model file")
        source = self._workspace(work) / f"model{files[0].ext}"
        self._write(run.user, files[0], source)
        self._progress(run, Stage.CONVERTING, 50.0, None)
        if files[0].ext == ".usdz":
            engine = self.hooks.engine()
            if not hasattr(engine, "convert"):
                raise _Failed("engine_not_ready", "USDZ models need a Mac in this version")
            source = cast(Converter, engine).convert(source, work, run.cancel)
        self._progress(run, Stage.SAVING, 97.0, None)
        return self._store(run, source.read_bytes(), started, {
            "method": IMPORTED, "engine_version": "", "metric": False,
            "format": files[0].ext.lstrip(".")})

    def _store(self, run: _Run, glb: bytes, started: float,
               method: dict[str, object]) -> str:
        shape = bounds(glb)
        sources = self._check_sources(run)
        if run.cancel.is_set():
            raise _Failed("cancelled", "Cancelled")
        photos = cast(int, run.body.get("photos") or 0)
        provenance: dict[str, object] = {
            **method, "detail": run.body["detail"], "photos_used": photos,
            "photos_uploaded": photos - len(sources), "photos_from_memories": len(sources),
            "frames": run.body.get("frames"), "built_at": _iso(self.vault.clock_ms()),
            "duration_s": round(time.monotonic() - started, 1),
            "app_version": self.hooks.version}
        return self.vault.save_model(run.user, glb, {
            "place": run.body["place"], "name": run.body["name"],
            "capture_id": run.body["capture_id"], "job_id": run.body["job_id"],
            "bounds": shape, "placement": run.body["placement"], "provenance": provenance,
            "sources": sources}, still_valid=lambda: self._still_valid(run, sources))

    def _still_valid(self, run: _Run, sources: list[str]) -> None:
        """Inside the model's inserting transaction: refuse it if a photo or the place went
        while it was being built."""
        if run.cancel.is_set():
            raise _Failed(run.abort_code or "cancelled", "Cancelled")
        if not self.hooks.place_exists(cast(str, run.body["place"])):
            raise _Failed("place_gone", "The place was removed")
        if any(self.hooks.memory_photo(run.user, ref) is None for ref in sources):
            raise _Failed("photos_gone", "A photo of this set was removed or forgotten")
