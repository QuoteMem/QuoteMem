"""3D models of places, built on this computer from the user's own overlapping photos.

Only multi-photo reconstruction: a model is what 20 to 200 real photos of one thing show,
never geometry generated from a single picture. macOS uses Apple Object Capture through the
app's helper program; Windows and Linux use COLMAP and OpenMVS on the CPU after a one-time
download the user confirms (`engines`). No photo or model leaves the computer: nothing here
sends one anywhere, and neither the cloud copy nor an export carries them.

- `vault`: the sealed file of capture photos, models and jobs.
- `jobs`: the build queue (one at a time; cancel; restart-safe).
- `media`: what an uploaded photo and a model must be.
- `service`: the feature as the console and the command line use it.
- `routes`: the console routes; `cli`: ``quotemem place model``.

The routes and the command line are described in ``docs/cli.md``.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from quotemem.agent.place_models.service import SHOWN, MemoryPhotos, PlaceModels

if TYPE_CHECKING:
    from quotemem.agent.photos import PhotoStore, SubjectPhotos

__all__ = ["MemoryPhotos", "PlaceModels", "connect", "place_exists", "place_removed"]


def place_exists(data_dir: Path, place: str) -> bool:
    """Whether ``place`` is the built-in waterfront or a pack installed in this folder."""
    from quotemem.agent.places import WATERFRONT, Place, State
    from quotemem.agent.places.local import lookup

    if place == WATERFRONT["id"]:
        return True
    pack = lookup(data_dir, place)
    return pack is not None and Place(data_dir, pack).view()["state"] == State.READY


def place_removed(data_dir: Path, place: str) -> bool:
    """Whether ``place`` is gone from this folder: not the waterfront, and no pack by that id
    or one with nothing installed (a pack being downloaded or checked is not gone)."""
    from quotemem.agent.places import WATERFRONT, Place, State
    from quotemem.agent.places.local import lookup

    if place == WATERFRONT["id"]:
        return False
    pack = lookup(data_dir, place)
    return pack is None or Place(data_dir, pack).view()["state"] == State.ABSENT


def memory_photos(photos: SubjectPhotos | None,
                  store: Callable[[], PhotoStore | None]) -> MemoryPhotos:
    """The memory photos as place models read them: settled reads of the photo vault."""
    from quotemem.agent.photos import PhotoError
    from quotemem.core.errors import QuoteMemError

    def states(user: str) -> dict[str, tuple[str, int, int]] | None:
        current = store()
        if photos is None or current is None:
            return {} if photos is None else None
        try:
            return photos.attachment_states(user, current)
        except (PhotoError, QuoteMemError):
            return None

    def picture(user: str, item: str) -> bytes | None:
        current = store()
        if photos is None or current is None:
            return None
        try:
            found = photos.attachment(user, current, "get", {"item_id": item})
        except (PhotoError, QuoteMemError):
            return None
        image = cast(str, found.get("image", ""))
        return base64.b64decode(image.partition(",")[2]) if image.startswith("data:") else None

    def size(user: str, item: str) -> tuple[int, int] | None:
        found = (states(user) or {}).get(item)
        return None if found is None or found[0] != SHOWN else (found[1], found[2])

    return MemoryPhotos(picture=picture, states=states, size=size)


def connect(data_dir: Path, store_key: Callable[[], bytes], photos: SubjectPhotos | None,
            store: Callable[[], PhotoStore | None], *, version: str = "",
            log: Callable[[dict[str, object]], None] = lambda _event: None) -> PlaceModels:
    """The place models of a running service's data folder."""
    return PlaceModels(data_dir, store_key, memory_photos(photos, store),
                       lambda place: place_exists(data_dir, place), version=version, log=log,
                       place_removed=lambda place: place_removed(data_dir, place))
