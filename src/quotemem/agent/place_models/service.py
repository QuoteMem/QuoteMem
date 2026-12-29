"""The place-model feature as the console and the command line use it (contract v2).

`PlaceModels` joins the sealed file (`ModelVault`), the build queue (`ModelJobs`), this
computer's engine (`engines.platform_engine`) and the one-time engine download. It reads the
user's memory photos only through the photo vault's settled reads, and `settle` removes every
model built from a memory photo that is no longer shown (removed, or taken by a forget).
"""

from __future__ import annotations

import json
import math
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, cast

from quotemem.agent.place_models.engines import (
    DETAILS,
    Detail,
    Engine,
    EngineError,
    EngineState,
    Installable,
    platform_engine,
)
from quotemem.agent.place_models.jobs import IMPORTED, JobHooks, ModelJobs, public_job, work_root
from quotemem.agent.place_models.kinds import (
    ACTIVE_STATES,
    DOWNLOAD_STATES,
    OFFER_STATES,
    EngineStatus,
    InstallError,
    JobState,
)
from quotemem.agent.place_models.uploads import Uploads, decode
from quotemem.agent.place_models.vault import (
    MAX_CAPTURE_PHOTOS,
    MODELS_FILE,
    ModelVault,
    VaultError,
)
from quotemem.core import service_log

__all__ = ["MIN_PHOTOS", "SHOWN", "MemoryPhotos", "PlaceModels"]

MIN_PHOTOS: Final = 20
PLACE_CENTER: Final = "place_center"
"""A placement at the origin of the place's scene: no position of its own."""
RESTARTABLE_STATES: Final = frozenset({JobState.FAILED, JobState.CANCELLED})
SHOWN: Final = "shown"
MAX_NAME: Final = 80


@dataclass(frozen=True, slots=True)
class MemoryPhotos:
    """The user's memory photos, read through the photo vault's settled reads."""

    picture: Callable[[str, str], bytes | None]
    """A shown memory photo's bytes (user, id), or None."""
    states: Callable[[str], dict[str, tuple[str, int, int]] | None]
    """Every memory photo of a user: id → (state, width, height); None when the photos cannot
    be read now."""
    size: Callable[[str, str], tuple[int, int] | None]
    """A shown memory photo's width and height, or None."""


def _text(request: Mapping[str, object], name: str, limit: int = 128) -> str:
    value = request.get(name)
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise VaultError("invalid_request", f"{name} is text")
    return value


def _number(value: object, low: float, high: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(
            value) or not low <= float(value) <= high:
        raise VaultError("invalid_request", f"{name} is a number from {low} to {high}")
    return float(value)


def placement(value: object, source: str = "user") -> dict[str, object]:
    """A checked contract ``Placement``. One at the centre of the place (``source``
    `PLACE_CENTER`, ``lat`` and ``lon`` null) keeps its null position; any other position is
    checked as latitude and longitude in degrees."""
    if not isinstance(value, dict):
        raise VaultError("invalid_request", "placement is an object")
    given = cast(dict[str, object], value)
    centre = given.get("source") == PLACE_CENTER and given.get("lat") is None \
        and given.get("lon") is None
    return {"lat": None if centre else _number(given.get("lat"), -90, 90, "lat"),
            "lon": None if centre else _number(given.get("lon"), -180, 180, "lon"),
            "heading_deg": _number(given.get("heading_deg", 0.0), 0, 360, "heading_deg"),
            "scale_m": _number(given.get("scale_m", 1.0), 1e-4, 1e4, "scale_m"),
            "source": PLACE_CENTER if centre else source}


def _gps(value: object) -> tuple[float, float] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise VaultError("invalid_request", "gps is {lat, lon} or null")
    given = cast(dict[str, object], value)
    return (_number(given.get("lat"), -90, 90, "lat"),
            _number(given.get("lon"), -180, 180, "lon"))


class PlaceModels:
    """One data folder's place models.

    Args:
        data_dir: The data folder.
        store_key: Reads the store's key file.
        photos: The memory photos.
        place_exists: Whether a place id names a place this folder has.
        version: QuoteMem's version, for provenance.
        engine: This computer's engine (default `platform_engine`).
        place_removed: Whether a place id names a place this folder no longer has (`sweep`
            removes what was left of it when its removal was cut short).
    """

    def __init__(self, data_dir: Path, store_key: Callable[[], bytes], photos: MemoryPhotos,
                 place_exists: Callable[[str], bool], *, version: str = "",
                 engine: Callable[[], Engine] | None = None,
                 log: Callable[[dict[str, object]], None] = lambda _event: None,
                 vault: ModelVault | None = None,
                 place_removed: Callable[[str], bool] = lambda _place: False) -> None:
        self.vault = vault or ModelVault(data_dir / MODELS_FILE, store_key)
        self.photos = photos
        self.place_exists = place_exists
        self.place_removed = place_removed
        found: list[Engine] = []

        def engine_now() -> Engine:
            if not found:
                found.append((engine or (lambda: platform_engine(data_dir)))())
            return found[0]

        self.engine = engine_now
        self.jobs = ModelJobs(self.vault, data_dir, JobHooks(
            engine=engine_now, memory_photo=photos.picture, place_exists=place_exists,
            version=version, log=log))
        self.uploads = Uploads(self.vault, engine_now, work_root(data_dir))
        self.stopping: Callable[[], bool] = lambda: False
        """Whether the service is stopping (set by the service): no build starts then."""
        self._install: threading.Thread | None = None
        self._install_cancel = threading.Event()
        self._install_state: EngineState | None = None

    # Engine -----------------------------------------------------------------------------
    def busy(self) -> bool:
        """Whether an engine download or build is outstanding."""
        if self._install is not None and self._install.is_alive():
            return True
        return self.vault.exists() and any(
            body.get("state") in ACTIVE_STATES for _, body in self.vault.jobs())

    def engine_state(self) -> EngineState:
        return self._install_state or self.engine().state()

    def capability(self) -> dict[str, object]:
        state = self.engine_state()
        return {"engine": state.public(), "min_photos": MIN_PHOTOS,
                "max_photos": MAX_CAPTURE_PHOTOS, "details": [str(d) for d in state.details],
                "message": None if state.ready else _message(state)}

    def install(self, request: Mapping[str, object]) -> dict[str, object]:
        self._accepting()
        state = self.engine_state()
        wanted = sum(item.bytes for item in state.download)
        if self._install is not None and self._install.is_alive():
            raise VaultError("engine_busy", "The engine is downloading")
        if state.state not in OFFER_STATES or not hasattr(
                self.engine(), "install"):
            raise VaultError("engine_not_ready", "Nothing to download",
                             {"engine": state.public()})
        if request.get("confirm_bytes") != wanted:
            raise VaultError("download_not_confirmed", "Confirm the download's size")
        self._install_cancel.clear()
        self._install = threading.Thread(target=self._run_install, args=(service_log.asking(),),
                                         name="place-models-install", daemon=True)
        self._install_state = replace(state, state=EngineStatus.DOWNLOADING, percent=0.0)
        self._install.start()
        return {"engine": self.engine_state().public()}

    def _run_install(self, asked: service_log.LogId | None) -> None:
        engine = self.engine()

        def progress(stage: str, percent: float) -> None:
            # The engine's own state carries the bytes received and the rate.
            self._install_state = replace(engine.state(), state=stage, percent=percent)

        with service_log.working(asked):
            try:
                cast(Installable, engine).install(progress, self._install_cancel)
            except EngineError as error:
                if error.code != InstallError.CANCELLED:
                    service_log.fault(service_log.Place.PLACE_MODELS, error, told=True)
                # The engine's state keeps what a later call resumes from (bytes received).
                self._install_state = replace(engine.state(), state=EngineStatus.DOWNLOAD_FAILED,
                                              reason=error.code)
                return
            service_log.work(service_log.Place.PLACE_MODELS, done=1)
        self._install_state = None

    def add_engine_file(self, request: Mapping[str, object]) -> dict[str, object]:
        """Take an engine file the user downloaded by hand (``{"path": ...}``)."""
        engine = self.engine()
        if not hasattr(engine, "add_file"):
            raise VaultError("engine_not_ready", "This engine has nothing to download",
                             {"engine": self.engine_state().public()})
        if self._install is not None and self._install.is_alive():
            raise VaultError("engine_busy", "The engine is downloading")
        try:
            name = cast(Installable, engine).add_file(Path(_text(request, "path", 4096)))
        except EngineError as error:
            raise VaultError("engine_file_refused",
                             "This file is not one of the engine's files") from error
        except OSError as error:
            raise VaultError("engine_file_refused", "The file cannot be read") from error
        self._install_state = None
        return {"engine": self.engine_state().public(), "added": name}

    def cancel_install(self) -> dict[str, object]:
        self._install_cancel.set()
        return {"engine": self.engine_state().public()}

    # Reads ------------------------------------------------------------------------------
    def _served(self, user: str) -> set[str]:
        """Settle the user and return the models that may be served now: those whose memory
        photos are all shown (one held or asking hides the model, one gone removes it)."""
        states = self._states(user)
        if states is not None:
            self.settle_user(user, set(states))
        shown = {item for item, (state, _w, _h) in (states or {}).items() if state == SHOWN}
        return {model for model, sources in self.vault.model_sources(user).items()
                if sources <= shown}

    def _states(self, user: str) -> dict[str, tuple[str, int, int]] | None:
        if not self.vault.exists() or not self.vault.memory_refs(user):
            return None
        states = self.photos.states(user)
        if states is None:
            raise VaultError("store_unavailable", "The photos are being checked. Try again")
        return states

    def listing(self, user: str, place: str | None) -> dict[str, object]:
        served = self._served(user)
        models = [m for m in self.vault.models(user)
                  if place in (None, m["place"]) and m["model_id"] in served]
        jobs = [public_job(body) for _user, body in self.vault.jobs(user)
                if place in (None, body.get("place"))]
        return {"capability": self.capability(), "models": models, "jobs": jobs,
                "captures": self.vault.captures(user) if self.vault.exists() else []}

    def glb(self, user: str, model: str) -> tuple[bytes, int]:
        if model not in self._served(user):
            raise VaultError("model_not_found", "No such model")
        return self.vault.glb(user, model)

    def job(self, user: str, job: str) -> dict[str, object]:
        return {"job": public_job(self.vault.job(user, job))}

    # Captures ---------------------------------------------------------------------------
    def new_capture(self, user: str) -> dict[str, object]:
        return {"capture": self.vault.capture_view(user, self.vault.new_capture(user))}

    def put_photo(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        capture, key = _text(request, "capture_id"), _text(request, "request_key", 256)
        photo = self.uploads.photo(user, capture, key, decode(request.get("picture"), "picture"),
                                   _gps(request.get("gps")))
        view = self.vault.capture_view(user, capture)
        listed = [p for p in cast(list[dict[str, object]], view["photos"])
                  if p["photo_id"] == photo]
        return {"capture": view, "photo": listed[0]}

    def put_file(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        """One chunk of a video or a model file to import."""
        return self.uploads.chunk(user, request)

    def add_memory_photos(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        capture, ids = _text(request, "capture_id"), request.get("attachment_ids")
        if not isinstance(ids, list) or not ids or len(cast(list[object], ids)) > 200:
            raise VaultError("invalid_request", "attachment_ids is a list of 1 to 200 ids")
        sizes: dict[str, tuple[int, int]] = {}
        for ref in cast(list[object], ids):
            size = self.photos.size(user, ref) if isinstance(ref, str) else None
            if size is None:
                raise VaultError("photo_not_found", "No such memory photo")
            sizes[cast(str, ref)] = size
        self.vault.add_memory(user, capture, sizes)
        return {"capture": self.vault.capture_view(user, capture)}

    def remove_photo(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        capture = _text(request, "capture_id")
        self.vault.remove_photo(user, capture, _text(request, "photo_id"))
        return {"capture": self.vault.capture_view(user, capture)}

    # Jobs -------------------------------------------------------------------------------
    def _accepting(self) -> None:
        """Refuse a new build or download while the service stops.

        Raises:
            VaultError: ``service_stopping``.
        """
        if self.stopping():
            raise VaultError("service_stopping", "QuoteMem is stopping")

    def start(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        self._accepting()
        capture, place = _text(request, "capture_id"), _text(request, "place")
        name = _text(request, "name", MAX_NAME)
        detail = request.get("detail", str(Detail.PREVIEW))
        if detail not in DETAILS:
            raise VaultError("invalid_request", "detail is preview, reduced, medium or full")
        if not self.place_exists(place):
            raise VaultError("place_not_found", "No such place")
        view = self.vault.capture_view(user, capture)
        return {"job": public_job(self._submit(user, view, {
            "capture_id": capture, "place": place, "name": name, "detail": detail,
            "method": self._method(view)}, request.get("placement")))}

    def _method(self, view: Mapping[str, object]) -> str | None:
        """``imported`` for a capture holding a model file, else the engine (which must be
        ready to reconstruct)."""
        if view.get("model_files"):
            return IMPORTED
        state = self.engine_state()
        if not state.ready:
            raise VaultError("engine_not_ready", _message(state), {"engine": state.public()})
        return state.id

    def _submit(self, user: str, view: Mapping[str, object], settings: dict[str, object],
                where: object, *, kept: bool = False) -> dict[str, object]:
        """Queue a job; ``where`` is the request's placement, or with ``kept`` the earlier
        job's own (already checked)."""
        count = cast(int, view["count"])
        if settings["method"] != IMPORTED and count < MIN_PHOTOS and not view.get("videos"):
            raise VaultError("too_few_photos",
                             f"A model needs at least {MIN_PHOTOS} photos or a video")
        proposed = view.get("proposed_placement")
        chosen = where if kept else placement(where) if where is not None else (
            proposed if proposed is not None else {
                "lat": None, "lon": None, "heading_deg": 0.0, "scale_m": 1.0,
                "source": PLACE_CENTER})
        job = f"pj_{secrets.token_hex(12)}"
        body: dict[str, object] = {
            **settings, "job_id": job, "state": "queued", "stage": None, "percent": 0.0,
            "eta_s": None, "error": None, "model_id": None, "restarts": 0,
            "created_ms": self.vault.clock_ms(), "started_ms": None, "finished_ms": None,
            "photos": count, "placement": chosen}
        return self.jobs.submit(user, body)

    def restart(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        self._accepting()
        old = self.vault.job(user, _text(request, "job_id"))
        if old.get("state") not in RESTARTABLE_STATES:
            raise VaultError("job_finished", "Only a failed or cancelled job starts again",
                             {"job": public_job(old)})
        if not self.place_exists(cast(str, old["place"])):
            raise VaultError("place_not_found", "No such place")
        view = self.vault.capture_view(user, cast(str, old["capture_id"]))
        settings = dict(capture_id=old["capture_id"], place=old["place"], name=old["name"],
                        detail=old["detail"])
        return {"job": public_job(self._submit(user, view, {
            **settings, "method": self._method(view)}, old.get("placement"), kept=True))}

    def cancel(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        return {"job": public_job(self.jobs.cancel(user, _text(request, "job_id")))}

    # Models -----------------------------------------------------------------------------
    def set_placement(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        model = _text(request, "model_id")
        self.vault.update_model(user, model, "placement",
                                json.dumps(placement(request.get("placement"))))
        return {"model": self.vault.model(user, model)}

    def rename(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        model = _text(request, "model_id")
        self.vault.update_model(user, model, "name", _text(request, "name", MAX_NAME))
        return {"model": self.vault.model(user, model)}

    def delete(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        keys = {"model_id", "capture_id", "job_id"} & request.keys()
        if len(keys) != 1:
            raise VaultError("invalid_request", "Name one model_id, capture_id or job_id")
        key = keys.pop()
        target = _text(request, key)
        if key == "model_id":
            removed = {"models": self.vault.delete_model(user, target), "photos": 0, "jobs": 0}
        elif key == "capture_id":
            self._stop_jobs(user, lambda body: body.get("capture_id") == target)
            removed = self.vault.delete_capture(user, target)
        else:
            self._stop_jobs(user, lambda body: body.get("job_id") == target)
            removed = {"models": 0, "photos": 0, "jobs": self.vault.drop_job(user, target)}
        return {"removed": removed}

    def _stop_jobs(self, user: str, chosen: Callable[[dict[str, object]], bool]) -> None:
        for owner, body in self.vault.jobs(user):
            if chosen(body) and body.get("state") in ACTIVE_STATES:
                self.jobs.cancel(owner, cast(str, body["job_id"]))

    # Removal ----------------------------------------------------------------------------
    def delete_user(self, user: str) -> dict[str, int]:
        self._stop_jobs(user, lambda _body: True)
        return self.vault.delete_user(user)

    def remove_place(self, place: str) -> dict[str, int]:
        for user, body in self.vault.jobs():
            if body.get("place") == place and body.get("state") in ACTIVE_STATES:
                self.jobs.cancel(user, cast(str, body["job_id"]))
        return self.vault.remove_place(place)

    def settle(self, user: str) -> int:
        """Remove what was built from memory photos the user no longer has; how many models.

        Raises:
            VaultError: ``store_unavailable`` when the memory photos cannot be read now and
                something here depends on them.
        """
        states = self._states(user)
        return 0 if states is None else self.settle_user(user, set(states))

    def settle_user(self, user: str, live: set[str]) -> int:
        """Remove every model built from, and every reference to, a memory photo of ``user``
        that is not in ``live`` (the memory photos the user still has, in any state), and end
        a build that used one with ``photos_gone``; how many models were removed."""
        gone = self.vault.memory_refs(user) - live
        if not gone:
            return 0
        for capture in self.vault.captures_using(user, gone):
            for _owner, body in self.vault.jobs(user):
                if body.get("capture_id") == capture and body.get("state") in ACTIVE_STATES:
                    self.jobs.abort(user, cast(str, body["job_id"]), "photos_gone")
        return self.vault.drop_missing(user, live)["models"]

    def models_from(self, user: str, items: set[str]) -> list[tuple[str, str, str]]:
        """(model id, place, name) of every model built from one of the memory photos
        ``items`` (the forget preview's ``model_fates``)."""
        return self.vault.models_from(user, items)

    def sweep(self, stopped: threading.Event | None = None) -> tuple[int, int]:
        """Remove what is left of removed places, then settle every user, but no other one
        once ``stopped``; (models removed, users not readable now)."""
        removed = failed = 0
        if stopped is not None and stopped.is_set():
            return removed, failed
        for place in sorted(self.vault.places()):
            if self.place_removed(place):
                removed += self.remove_place(place)["models"]
        for user in self.vault.users():
            if stopped is not None and stopped.is_set():
                break
            try:
                removed += self.settle(user)
            except VaultError:
                failed += 1
        return removed, failed


_PLATFORM: Final = ("Building models from photos needs a Mac with Apple silicon, or a 64-bit "
                    "Windows or Linux computer the reconstruction engine supports.")
_REASONS: Final[dict[str, str]] = {
    "insufficient_memory": "This computer has too little memory to build a model from photos.",
    "runtime_missing": ("Photo models need the Microsoft Visual C++ Redistributable (x64); "
                        "install it from Microsoft, then try again: "
                        "https://aka.ms/vs/17/release/vc_redist.x64.exe"),
    "not_macos": _PLATFORM, "unsupported_platform": _PLATFORM,
}
"""What the console says when the engine cannot run, by its reason."""


def _message(state: EngineState) -> str:
    if state.min_glibc:
        return f"OpenMVS needs x64 Linux with glibc {state.min_glibc} or later."
    if state.state in OFFER_STATES:
        return ("Building models on this computer needs a one-time download of the "
                "reconstruction engine (COLMAP and OpenMVS).")
    if state.state in DOWNLOAD_STATES:
        return "The reconstruction engine is being downloaded."
    return _REASONS.get(state.reason or "", "This computer cannot build models from photos.")
