"""The console routes of place models (contract v2, ``/console/api/place-model*``).

Each route is a POST of one JSON object; `ROUTES` maps it to what it runs. ``place-model/glb``
answers the model's bytes rather than JSON (`GLB_ROUTE`). A refusal is a `VaultError` whose
code `ERROR_STATUS` turns into the HTTP status; any other code is 503.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Final

from quotemem.agent.place_models.service import PlaceModels
from quotemem.agent.place_models.vault import VaultError

__all__ = ["BODY_LIMIT", "CHANGING", "ERROR_STATUS", "GLB_ROUTE", "LIST_ROUTE", "ROUTES",
           "answer", "error_body"]

type Handler = Callable[[PlaceModels, str, Mapping[str, object]], dict[str, object]]

LIST_ROUTE: Final = "place-models"
GLB_ROUTE: Final = "place-model/glb"
PUT_ROUTE: Final = "place-model/photo/put"
FILE_ROUTE: Final = "place-model/file/put"
ENGINE_ROUTE: Final = "place-model/engine"
"""The engine routes' common start; they need no user."""
BODY_LIMIT: Final = 17 * 1_048_576
"""The largest body of `PUT_ROUTE`: a 12 MiB picture in base64, and the fields around it
(also enough for a 4 MiB chunk of `FILE_ROUTE`)."""


def _list(models: PlaceModels, user: str, request: Mapping[str, object]) -> dict[str, object]:
    place = request.get("place")
    return models.listing(user, place if isinstance(place, str) else None)


def _capture(models: PlaceModels, user: str, _request: Mapping[str, object]
             ) -> dict[str, object]:
    return models.new_capture(user)


def _engine(models: PlaceModels, _user: str, _request: Mapping[str, object]
            ) -> dict[str, object]:
    return {"engine": models.engine_state().public()}


def _install(models: PlaceModels, _user: str, request: Mapping[str, object]
             ) -> dict[str, object]:
    return models.install(request)


def _engine_file(models: PlaceModels, _user: str, request: Mapping[str, object]
                 ) -> dict[str, object]:
    return models.add_engine_file(request)


def _cancel_install(models: PlaceModels, _user: str, _request: Mapping[str, object]
                    ) -> dict[str, object]:
    return models.cancel_install()


ROUTES: Final[Mapping[str, Handler]] = {
    LIST_ROUTE: _list,
    "place-model/capture": _capture,
    PUT_ROUTE: lambda models, user, request: models.put_photo(user, request),
    FILE_ROUTE: lambda models, user, request: models.put_file(user, request),
    "place-model/photo/add": lambda models, user, request: models.add_memory_photos(
        user, request),
    "place-model/photo/remove": lambda models, user, request: models.remove_photo(
        user, request),
    "place-model/start": lambda models, user, request: models.start(user, request),
    "place-model/job": lambda models, user, request: models.job(
        user, str(request.get("job_id", ""))),
    "place-model/cancel": lambda models, user, request: models.cancel(user, request),
    "place-model/restart": lambda models, user, request: models.restart(user, request),
    "place-model/placement": lambda models, user, request: models.set_placement(
        user, request),
    "place-model/rename": lambda models, user, request: models.rename(user, request),
    "place-model/delete": lambda models, user, request: models.delete(user, request),
    ENGINE_ROUTE: _engine,
    "place-model/engine/install": _install,
    "place-model/engine/cancel": _cancel_install,
    "place-model/engine/file": _engine_file,
}
"""Every JSON route and what it runs (`GLB_ROUTE` is served apart)."""
ACCEPTED: Final = frozenset({"place-model/start", "place-model/restart",
                             "place-model/engine/install"})
"""The routes that answer 202."""
CHANGING: Final = frozenset(ROUTES) - {LIST_ROUTE, "place-model/job", "place-model/engine"}
"""The routes that change something (logged with counts only)."""
ERROR_STATUS: Final[Mapping[str, int]] = {
    "invalid_request": 400, "capture_not_found": 404, "model_not_found": 404,
    "job_not_found": 404, "place_not_found": 404, "photo_not_found": 404,
    "job_finished": 409, "capture_busy": 409, "too_many_photos": 409,
    "model_space_full": 409, "engine_busy": 409, "upload_finishing": 409,
    "service_stopping": 409,
    "photo_too_large": 413,
    "photo_type_refused": 422, "photo_unreadable": 422, "photo_size_refused": 422,
    "too_few_photos": 422, "engine_not_ready": 422, "download_not_confirmed": 422,
    "engine_file_refused": 422,
    "store_unavailable": 503,
}


def error_body(error: VaultError) -> dict[str, object]:
    """A refusal as the contract's error body: its code, message and what it carries."""
    return {**error.extra, "code": error.code, "message": str(error)}


def answer(models: PlaceModels, user: str, route: str,
           request: Mapping[str, object]) -> tuple[int, dict[str, object]]:
    """Run one JSON route: (status, document); a refusal is ``{"code", "message"}``."""
    try:
        result = ROUTES[route](models, user, request)
    except VaultError as error:
        return ERROR_STATUS.get(error.code, 503), error_body(error)
    except (OSError, sqlite3.Error):
        return 503, {"code": "store_unavailable",
                     "message": "The place models cannot be read now"}
    return (202 if route in ACCEPTED else 200), result
