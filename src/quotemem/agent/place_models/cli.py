"""``quotemem place model``: build and manage 3D models of places from your own photos.

Every command talks to the running service (``/agent/place-models/<route>``, from this
computer, with the service's token), so builds run in the service's one queue and the console
shows them. Prints JSON lines like the other ``quotemem place`` commands, with or without
``--json``.

    quotemem place model status
    quotemem place model build --place <place> --name <name> <photo or folder>...
        [--detail <detail>] [--at <lat>,<lon>] [--heading <degrees>] [--scale <metres>]
        [--wait]
    quotemem place model list [--place <place>]
    quotemem place model jobs
    quotemem place model progress <job> [--follow]
    quotemem place model cancel <job>
    quotemem place model delete <model>
    quotemem place model place <model> --at <lat>,<lon> [--heading <degrees>]
        [--scale <metres>]
    quotemem place model export <model> <file>.glb
    quotemem place model engine [--install] [--yes] [--file <path>]
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, cast

import httpx

from quotemem.agent.memories import write_private
from quotemem.agent.place_models.engines import Detail
from quotemem.agent.place_models.kinds import (
    DOWNLOAD_STATES,
    FINISHED_STATES,
    OFFER_STATES,
    EngineStatus,
    JobState,
)
from quotemem.core.arguments import path_word, wait_seconds
from quotemem.core.errors import QuoteMemError, in_words
from quotemem.core.terminal import notice

__all__ = ["add_model_commands", "run_model"]

PREFIX: Final = "/agent/place-models/"
PHOTO_TYPES: Final = frozenset({".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"})


class Command(StrEnum):
    STATUS = "status"
    BUILD = "build"
    LIST = "list"
    JOBS = "jobs"
    PROGRESS = "progress"
    CANCEL = "cancel"
    DELETE = "delete"
    PLACE = "place"
    EXPORT = "export"
    ENGINE = "engine"


def _at(value: str) -> tuple[float, float]:
    lat, _, lon = value.partition(",")
    try:
        return float(lat), float(lon)
    except ValueError as error:
        raise argparse.ArgumentTypeError("LAT,LON in degrees") from error


def add_model_commands(parser: argparse.ArgumentParser, url_help: str) -> None:
    """Register ``quotemem place model`` on the ``place model`` parser."""
    parser.add_argument("model_action", choices=list(Command), metavar="action",
                        help=", ".join(Command))
    parser.add_argument("items", nargs="*", metavar="ARG",
                        help="photos or folders (build); JOB_ID or MODEL_ID; OUT.glb (export)")
    parser.add_argument("--place", default=None, help="The place id (`quotemem place list`)")
    parser.add_argument("--name", default=None, help="The model's name")
    parser.add_argument("--detail", default=Detail.PREVIEW, choices=list(Detail))
    parser.add_argument("--at", type=_at, default=None, metavar="LAT,LON",
                        help="Where the model stands (default: the photos' GPS, if any)")
    parser.add_argument("--heading", type=float, default=0.0, help="Degrees clockwise from north")
    parser.add_argument("--scale", type=float, default=1.0, help="Metres per model unit")
    parser.add_argument("--wait", "--follow", dest="wait", action="store_true",
                        help="Print progress until the build ends")
    parser.add_argument("--install", action="store_true",
                        help="Download the reconstruction engine (Windows and Linux)")
    parser.add_argument("--file", type=path_word, default=None, metavar="PATH",
                        help="An engine file you downloaded yourself (engine)")
    parser.add_argument("--yes", action="store_true", help="Do not ask")
    parser.add_argument("--json", action="store_true",
                        help="JSON output (every command prints JSON lines with or without it)")
    parser.add_argument("--data-dir", type=path_word, default=None)
    parser.add_argument("--url", default=None, help=url_help)
    parser.add_argument("--timeout-seconds", type=wait_seconds, default=120.0)


class _Service:
    def __init__(self, options: argparse.Namespace) -> None:
        from quotemem.agent.client import service_token, service_url
        from quotemem.agent.settings import default_data_dir

        self.data_dir = (cast(Path | None, options.data_dir)
                         or default_data_dir(os.environ)).expanduser()
        self.url = service_url(cast(str | None, options.url), os.environ, self.data_dir)
        self.token = service_token(self.url, self.data_dir, os.environ)
        self.seconds = cast(float, options.timeout_seconds)

    def call(self, route: str, body: Mapping[str, object]) -> tuple[int, httpx.Response]:
        from quotemem.agent.client import ListenerClient, unreachable, verify_listener

        try:
            with ListenerClient(timeout_seconds=self.seconds) as client:
                target = verify_listener(self.url, self.token, folder=self.data_dir,
                                         timeout_seconds=self.seconds, client=client)
                response = client.post(target + PREFIX + route, json=dict(body), headers={
                    "Authorization": f"Bearer {self.token}"})
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise unreachable(self.url, self.data_dir) from None
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy",
                                "The service did not finish answering") from None
        return response.status_code, response

    def json(self, route: str, body: Mapping[str, object]) -> tuple[int, dict[str, Any]]:
        status, response = self.call(route, body)
        try:
            document = cast(object, response.json())
        except ValueError:
            document = {"code": "invalid_response"}
        return status, cast(dict[str, Any], document) if isinstance(document, dict) else {}


def _photos(items: list[str]) -> Iterator[Path]:
    for item in items:
        path = Path(item).expanduser()
        if path.is_dir():
            yield from sorted(p for p in path.iterdir() if p.suffix.lower() in PHOTO_TYPES)
        else:
            yield path


def _need(status: int, document: dict[str, Any], expected: int = 200) -> dict[str, Any]:
    from quotemem.agent.client import service_refusal

    if status != expected:
        raise service_refusal(document, status)
    return document


def _upload(service: _Service, capture: str, photos: list[Path]) -> None:
    for index, path in enumerate(photos, 1):
        picture = base64.b64encode(path.read_bytes()).decode("ascii")
        _need(*service.json("place-model/photo/put", {
            "capture_id": capture, "request_key": secrets.token_hex(8), "picture": picture,
            "gps": None}))
        notice({"event": "uploaded", "photo": index, "of": len(photos)})


def _placement(options: argparse.Namespace) -> dict[str, object] | None:
    at = cast(tuple[float, float] | None, options.at)
    if at is None:
        return None
    return {"lat": at[0], "lon": at[1], "heading_deg": cast(float, options.heading) % 360,
            "scale_m": cast(float, options.scale)}


def _follow(service: _Service, job: str) -> int:
    last: tuple[object, object] | None = None
    while True:
        document = _need(*service.json("place-model/job", {"job_id": job}))["job"]
        now = (document.get("state"), document.get("percent"))
        if now != last:
            notice({"event": "job", **document})
            last = now
        if document.get("state") in FINISHED_STATES:
            return 0 if document.get("state") == JobState.DONE else 1
        time.sleep(1.0)


def _build(service: _Service, options: argparse.Namespace) -> int:
    if not options.place or not options.name:
        raise QuoteMemError("invalid_request", "--place and --name are required")
    photos = list(_photos(cast(list[str], options.items)))
    capture = _need(*service.json("place-model/capture", {}))["capture"]["capture_id"]
    _upload(service, capture, photos)
    job = _need(*service.json("place-model/start", {
        "capture_id": capture, "place": options.place, "name": options.name,
        "detail": options.detail, "placement": _placement(options)}), 202)["job"]
    notice({"event": "started", "job_id": job["job_id"], "photos": job["photos"]})
    return _follow(service, job["job_id"]) if options.wait else 0


def _refuse_items(action: str, count: int) -> None:
    """Refuse a command that names fewer or more things than it works on."""
    if action == Command.BUILD:
        return
    if action == Command.EXPORT:
        if count != 2:
            raise QuoteMemError("invalid_request", "export MODEL_ID OUT.glb")
    elif action in (Command.PROGRESS, Command.CANCEL, Command.DELETE, Command.PLACE):
        if count != 1:
            raise QuoteMemError("invalid_request", "Name one job or model")
    elif count:
        raise QuoteMemError("invalid_request", f"{action} takes no further words")


def _one(options: argparse.Namespace) -> str:
    return cast(list[str], options.items)[0]


def _export(service: _Service, options: argparse.Namespace) -> int:
    items = cast(list[str], options.items)
    status, response = service.call("place-model/glb", {"model_id": items[0]})
    if status != 200:
        _need(status, cast(dict[str, Any], response.json()))
    write_private(Path(items[1]).expanduser(), response.content)
    notice({"event": "exported", "bytes": len(response.content)})
    return 0


def _engine(service: _Service, options: argparse.Namespace) -> int:
    given = cast(Path | None, options.file)
    if given is not None:
        added = _need(*service.json("place-model/engine/file", {
            "path": str(given.expanduser().resolve())}))
        notice({"event": "engine_file", "added": added["added"], **added["engine"]})
        return 0
    engine = _need(*service.json("place-model/engine", {}))["engine"]
    notice({"event": "engine", **engine})
    if not options.install or engine.get("state") not in OFFER_STATES:
        return 0 if engine.get("state") == EngineStatus.READY else 1
    size = cast(int, engine["download"]["bytes"])
    if not options.yes and not (sys.stdin.isatty() and input(
            f"Download {size / 1_048_576:.0f} MB from "
            f"{', '.join(i['source'] for i in engine['download']['items'])}? [y/N] "
            ).strip().lower().startswith("y")):
        return 1
    _need(*service.json("place-model/engine/install", {"confirm_bytes": size}), 202)
    while (engine := _need(*service.json("place-model/engine", {}))["engine"])[
            "state"] in DOWNLOAD_STATES:
        notice({"event": "engine", "state": engine["state"], "percent": engine["percent"]})
        time.sleep(1.0)
    notice({"event": "engine", **engine})
    return 0 if engine["state"] == EngineStatus.READY else 1


def _simple(service: _Service, options: argparse.Namespace) -> int:
    action = cast(str, options.model_action)
    routes: dict[str, Callable[[], tuple[str, dict[str, object]]]] = {
        Command.STATUS: lambda: ("place-model/engine", {}),
        Command.LIST: lambda: ("place-models", {"place": options.place} if options.place
                               else {}),
        Command.JOBS: lambda: ("place-models", {}),
        Command.CANCEL: lambda: ("place-model/cancel", {"job_id": _one(options)}),
        Command.DELETE: lambda: ("place-model/delete", {"model_id": _one(options)}),
        Command.PLACE: lambda: ("place-model/placement", {"model_id": _one(options),
                                                          "placement": _placement(options)}),
    }
    route, body = routes[action]()
    document = _need(*service.json(route, body))
    notice({"jobs": document["jobs"]} if action == Command.JOBS else document)
    return 0


def run_model(options: argparse.Namespace) -> int:
    """Run one ``quotemem place model`` command; its exit status."""
    service = _Service(options)
    action = cast(str, options.model_action)
    try:
        _refuse_items(action, len(cast(list[str], options.items)))
        if action == Command.BUILD:
            return _build(service, options)
        if action == Command.PROGRESS:
            return _follow(service, _one(options)) if options.wait else _simple_job(
                service, _one(options))
        if action == Command.EXPORT:
            return _export(service, options)
        if action == Command.ENGINE:
            return _engine(service, options)
        return _simple(service, options)
    except (QuoteMemError, OSError) as error:
        notice({"error": getattr(error, "code", type(error).__name__), "message": in_words(error)})
        return 1


def _simple_job(service: _Service, job: str) -> int:
    notice(_need(*service.json("place-model/job", {"job_id": job})))
    return 0
