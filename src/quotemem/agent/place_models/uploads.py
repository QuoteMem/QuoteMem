"""Checking what the user adds to a capture: photos, HEIC photos, videos and model files.

JPEG, PNG and WebP photos are re-encoded without metadata (`media.clean_photo`). HEIC photos
and videos are written again by the engine's helper without their location data and camera
identifiers (`engines.Converter.strip`), keeping what reconstruction reads (an iPhone photo's
depth and gravity), after their position was read once to propose a placement; only that
cleaned copy is sealed. Only an engine that takes them accepts them (`EngineState.inputs`, the
Mac's Object Capture). Every check works on a decrypted copy in a private folder that is removed
at once. A GLB is checked like a built model (`media.bounds`); a USDZ is converted when it is
imported. Videos and model files arrive in chunks (`CHUNK_BYTES`) and count only once complete
and checked; a video's chunks are replaced by the cleaned copy in one transaction."""

from __future__ import annotations

import base64
import binascii
import secrets
import shutil
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

from quotemem.agent.place_models.engines import Converter, Engine, EngineError
from quotemem.agent.place_models.kinds import InputKind
from quotemem.agent.place_models.media import (
    MAX_GLB_BYTES,
    MAX_UPLOAD_BYTES,
    MAX_USDZ_BYTES,
    MAX_VIDEO_BYTES,
    bounds,
    clean_photo,
    sniff,
)
from quotemem.agent.place_models.vault import (
    HEIC,
    JPEG,
    MODEL,
    VIDEO,
    FileInfo,
    ModelVault,
    VaultError,
)
from quotemem.core.platform_files import ensure_private_directory

__all__ = ["CHUNK_BYTES", "PROBE_KINDS", "Uploads", "decode"]

CHUNK_BYTES: Final = 4 * 1_048_576
WAIT_S: Final = 20.0
"""How long a resent request waits for the one still checking its upload."""
REMEMBERED: Final = 512
"""How many refused uploads are remembered, so a resend gets the same refusal."""
_LIMITS: Final = {VIDEO: MAX_VIDEO_BYTES, ".usdz": MAX_USDZ_BYTES, ".glb": MAX_GLB_BYTES}
_MAC_ONLY_TYPES: Final = {InputKind.HEIC: "HEIC photos", InputKind.VIDEO: "Videos",
                          InputKind.USDZ: "USDZ models"}
PROBE_KINDS: Final = {InputKind.HEIC: InputKind.IMAGE, InputKind.VIDEO: InputKind.VIDEO,
                      InputKind.USDZ: InputKind.MODEL}
"""What the helper's probe must find for each kind of upload."""


def decode(value: object, name: str) -> bytes:
    try:
        return base64.b64decode(cast(str, value).encode("ascii"), validate=True)
    except (binascii.Error, AttributeError, UnicodeEncodeError) as error:
        raise VaultError("invalid_request", f"{name} is base64 text") from error


def _int(request: Mapping[str, object], name: str) -> int:
    value = request.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise VaultError("invalid_request", f"{name} is a whole number")
    return value


def _input_kind(kind: str) -> InputKind:
    """The engine input a chunked file needs: a video, or (a model file) a USDZ."""
    return InputKind.VIDEO if kind == VIDEO else InputKind.USDZ


def _gps(found: object) -> tuple[float, float] | None:
    if not isinstance(found, dict):
        return None
    given = cast(dict[str, object], found)
    lat, lon = given.get("lat"), given.get("lon")
    if isinstance(lat, int | float) and isinstance(lon, int | float):
        return float(lat), float(lon)
    return None


type Token = tuple[str, str, str]
"""One upload: the user, the capture and the client's request key."""


class Uploads:
    """Adds checked files to captures. One upload (`Token`) is handled by one request at a
    time: a resent request waits for the one in progress (up to `wait_s`, then answers that it
    is still finishing), then answers what that one stored or refused, so a file is never
    cleaned or sealed twice."""

    def __init__(self, vault: ModelVault, engine: Callable[[], Engine], temp: Path, *,
                 wait_s: float = WAIT_S) -> None:
        self.vault = vault
        self.engine = engine
        self.temp = temp
        self.wait_s = wait_s
        self._guard = threading.Lock()
        self._locks: dict[Token, threading.Lock] = {}
        self._refused: OrderedDict[Token, tuple[str, str]] = OrderedDict()

    @contextmanager
    def _turn(self, token: Token) -> Iterator[bool]:
        """Hold the upload; False when another request still holds it after `wait_s`."""
        with self._guard:
            lock = self._locks.setdefault(token, threading.Lock())
        held = lock.acquire(timeout=self.wait_s)
        try:
            yield held
        finally:
            if held:
                lock.release()

    def _refusal(self, token: Token) -> None:
        """Refuse again what this upload was refused before (a resend after a failed check)."""
        with self._guard:
            refused = self._refused.get(token)
        if refused is not None:
            raise VaultError(*refused)

    def _remember(self, token: Token, error: VaultError) -> None:
        with self._guard:
            self._refused[token] = (error.code, str(error))
            while len(self._refused) > REMEMBERED:
                self._refused.popitem(last=False)

    def _converter(self, kind: InputKind) -> Converter:
        engine = self.engine()
        if kind not in engine.state().inputs or not hasattr(engine, "probe"):
            raise VaultError("photo_type_refused",
                             f"{_MAC_ONLY_TYPES.get(kind, 'This file')} need a Mac in this version")
        return cast(Converter, engine)

    @contextmanager
    def _folder(self) -> Iterator[Path]:
        """A private folder for one check, removed however the check ends."""
        folder = self.temp / f"check-{secrets.token_hex(8)}"
        for path in (self.temp.parent, self.temp, folder):
            ensure_private_directory(path)
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _cleaned(self, kind: InputKind, raw: Path) -> tuple[dict[str, object], Path]:
        """Probe a HEIC photo or a video, then write it again without its location data;
        (what the probe read, the cleaned file beside ``raw``)."""
        converter = self._converter(kind)
        cleaned = raw.with_name(f"clean{raw.suffix}")
        try:
            probe = converter.probe(raw)
            if probe.get("kind") != PROBE_KINDS[kind]:
                raise VaultError("photo_unreadable", "The file cannot be read")
            converter.strip(raw, cleaned)
        except EngineError as error:
            raise VaultError("photo_unreadable", "The file cannot be read") from error
        return probe, cleaned

    def _usdz(self, raw: Path) -> dict[str, object]:
        try:
            return self._converter(InputKind.USDZ).probe(raw)
        except EngineError as error:
            raise VaultError("photo_unreadable", "The model cannot be read") from error

    def photo(self, user: str, capture: str, key: str, data: bytes,
              gps: tuple[float, float] | None) -> str:
        """Add one photo (JPEG, PNG, WebP or HEIC); its id (the same id for a resend).

        Raises:
            VaultError: the photo's refusal (again for a resend), or ``upload_finishing``
                while another request still checks it.
        """
        token = (user, capture, key)
        with self._turn(token) as held:
            if not held:
                raise VaultError("upload_finishing", "This photo is still being checked")
            self._refusal(token)
            known = self.vault.upload_state(user, capture, key)
            if known is not None:
                return known[0]
            try:
                return self._photo(user, capture, key, data, gps)
            except VaultError as error:
                self._remember(token, error)
                raise

    def _photo(self, user: str, capture: str, key: str, data: bytes,
               gps: tuple[float, float] | None) -> str:
        found = sniff(data[:64])
        if found is None or found[0] != HEIC:
            cleaned = clean_photo(data, gps)
            return self.vault.add_upload(user, capture, key, cleaned.jpeg, FileInfo(
                JPEG, ".jpg", cleaned.width, cleaned.height, cleaned.gps))
        if len(data) > MAX_UPLOAD_BYTES:
            raise VaultError("photo_too_large", "A photo is at most 12 MiB")
        with self._folder() as folder:
            raw = folder / "photo.heic"
            raw.write_bytes(data)
            probe, cleaned = self._cleaned(InputKind.HEIC, raw)
            stored = cleaned.read_bytes()
        return self.vault.add_upload(user, capture, key, stored, FileInfo(
            HEIC, ".heic", cast(int | None, probe.get("width")),
            cast(int | None, probe.get("height")), gps or _gps(probe.get("gps"))))

    def chunk(self, user: str, request: Mapping[str, object]) -> dict[str, object]:
        """Append one chunk of a video or model file; check it once complete."""
        capture, key = request.get("capture_id"), request.get("request_key")
        if not isinstance(capture, str) or not isinstance(key, str) or not 0 < len(key) <= 256:
            raise VaultError("invalid_request", "capture_id and request_key are text")
        data, offset, total = decode(request.get("data"), "data"), _int(
            request, "offset"), _int(request, "total_bytes")
        if len(data) > CHUNK_BYTES:
            raise VaultError("photo_too_large", "A chunk is at most 4 MiB")
        token = (user, capture, key)
        with self._turn(token) as held:
            if not held:
                return self._answer(user, capture, key, total, finishing=True)
            self._refusal(token)
            known = self.vault.upload_state(user, capture, key)
            if known is not None and known[1]:
                return self._answer(user, capture, key, total)
            info = self._info(data, offset, total, request)
            photo, received = self.vault.put_chunk(user, capture, key, info, offset, data)
            if received == total:
                try:
                    self._finish(user, capture, photo, info)
                except VaultError as error:
                    self._remember(token, error)
                    raise
            return {"file_id": photo, "received_bytes": received, "total_bytes": total,
                    "complete": received == total, "finishing": False,
                    "capture": self.vault.capture_view(user, capture)}

    def _answer(self, user: str, capture: str, key: str, total: int, *,
                finishing: bool = False) -> dict[str, object]:
        """What a resend gets: the stored file once checked, or that it is still finishing."""
        known = self.vault.upload_state(user, capture, key)
        done = known is not None and known[1] and not finishing
        return {"file_id": None if known is None else known[0],
                "received_bytes": total if done or finishing else 0, "total_bytes": total,
                "complete": done, "finishing": finishing,
                "capture": self.vault.capture_view(user, capture)}

    def _info(self, data: bytes, offset: int, total: int,
              request: Mapping[str, object]) -> FileInfo:
        kind, ext = request.get("kind"), request.get("ext")
        if offset == 0:
            found = sniff(data[:64])
            if found is None or found[0] not in (VIDEO, MODEL):
                raise VaultError("photo_type_refused",
                                 "A file is a video (MOV, MP4) or a model (GLB, USDZ)")
            kind, ext = found
        if kind not in (VIDEO, MODEL) or not isinstance(ext, str):
            raise VaultError("invalid_request", "kind and ext come with every later chunk")
        if not 0 < total <= _LIMITS.get(VIDEO if kind == VIDEO else ext, 0):
            raise VaultError("photo_too_large", "The file is too large")
        if kind == VIDEO or ext == ".usdz":
            self._converter(_input_kind(kind))
        return FileInfo(kind, ext, total=total)

    def _finish(self, user: str, capture: str, photo: str, info: FileInfo) -> None:
        try:
            checked = self._check(user, photo, info)
        except VaultError:
            self.vault.remove_photo(user, capture, photo)
            raise
        self.vault.finish_file(user, photo, checked)

    def _check(self, user: str, photo: str, info: FileInfo) -> FileInfo:
        def write(path: Path) -> None:
            self.vault.write_file(user, photo, path)

        with self._folder() as folder:
            raw = folder / f"file{info.ext}"
            write(raw)
            if info.ext == ".glb":
                bounds(raw.read_bytes())
                return info
            kind = _input_kind(info.kind)
            if kind == InputKind.USDZ:
                probe = self._usdz(raw)
            else:
                probe, cleaned = self._cleaned(kind, raw)
                self.vault.replace_file(user, photo, cleaned, CHUNK_BYTES)
        if probe.get("kind") != PROBE_KINDS[kind]:
            raise VaultError("photo_unreadable", "The file cannot be read")
        duration = probe.get("duration_s")
        return FileInfo(info.kind, info.ext, cast(int | None, probe.get("width")),
                        cast(int | None, probe.get("height")), None,
                        float(duration) if isinstance(duration, int | float) else None,
                        info.total)
