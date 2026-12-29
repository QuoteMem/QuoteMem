"""COLMAP and OpenMVS on the CPU: the place-model engine for Windows x64 and Linux x64.

Neither program ships with QuoteMem. Before first use the user downloads two upstream
release files, once:

- the COLMAP project's own ``pycolmap`` wheel from the Python Package Index, for SIFT
  features, matching, the sparse model and undistortion;
- the OpenMVS release archive from GitHub, for the dense cloud, the mesh and the texture.

Both are pinned below by size and SHA-256. The engine checks both pins before every run,
then unpacks them into the job's private work folder. Nothing unpacked is reused, and
nothing runs before that check. A file that fails it is deleted, so the engine asks for
the download again. The programs run as separate processes (``_colmap_worker.py``) and
die with QuoteMem. They read the job's photos from disk and send nothing anywhere.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Sequence
from enum import StrEnum
from io import BytesIO
from pathlib import Path, PureWindowsPath
from typing import IO, Any, Final, cast

import httpx

from quotemem.agent import computer, downloads
from quotemem.agent.downloads import Download, DownloadError, Problem, Source
from quotemem.agent.place_models.engines import (
    INSTALL_ERROR_KINDS,
    RUN_SECONDS,
    STOP_SECONDS,
    Detail,
    DownloadItem,
    EngineError,
    EngineState,
    Notes,
    Progress,
    Stage,
)
from quotemem.agent.place_models.kinds import EngineStatus, HelperEvent, InstallError
from quotemem.core.platform_files import ensure_private_directory, open_private_file

ENGINE_ID: Final = "colmap_openmvs"
VERSION: Final = "COLMAP 4.2.1 (pycolmap), OpenMVS 2.4.0"
MIN_MEMORY: Final = 4 * 1024**3
"""Below this much physical memory the engine is unsupported."""
_TAIL: Final = 20
_RUN_DISK: Final = 3 * 1024**3  # Unpacked programs, undistorted photos and depth maps.
_UNPACK: Final = 600 * 1024**2  # Room to unpack after a download.
_MAX_GLB: Final = 40 * 1024**2
_MIN_GLIBC: Final = (2, 38)
_WORKER: Final = Path(__file__).with_name("_colmap_worker.py")
_PYPI_MIRRORS: Final = (
    "https://files.pythonhosted.org/packages/",
    "https://mirrors.aliyun.com/pypi/packages/",
    "https://pypi.tuna.tsinghua.edu.cn/packages/",
    "https://mirrors.cloud.tencent.com/pypi/packages/",
)
"""The official file first, then domestic mirrors that keep PyPI's paths. Any source is
acceptable: only the pinned size and SHA-256 decide."""


def _wheel(tag: str, platform_tag: str, path: str, size: int, digest: str) -> Download:
    name = f"pycolmap-4.2.1-{tag}-{tag}-{platform_tag}.whl"
    return Download(name, size, digest, tuple(
        Source(httpx.URL(base).host, f"{base}{path}/{name}") for base in _PYPI_MIRRORS))


def _openmvs(name: str, size: int, digest: str) -> Download:
    return Download(name, size, digest, (downloads.github(_OPENMVS_RELEASE + name),))


_PYCOLMAP: Final = {
    ("linux", (3, 12)): _wheel(
        "cp312", "manylinux_2_28_x86_64",
        "a5/9a/a76e54e33730eceecb5da7eca38ad939cd6c69633339b3a53cf7299f7ea9", 38191187,
        "711cef7bd0d30326a5d75967043371c98667f24db305b8cd5cd19339d02a7073"),
    ("linux", (3, 13)): _wheel(
        "cp313", "manylinux_2_28_x86_64",
        "93/e0/80777090908de12600f6179cde9f52e246e07fa6223a2efe1d890a2ae69a", 38190144,
        "e5cc476b6cf787b49b644b802a1790db3cb074039e903eb91197740e60f296c9"),
    ("linux", (3, 14)): _wheel(
        "cp314", "manylinux_2_28_x86_64",
        "aa/98/4dfb5f6a977376fa409d557d9c8df4c44c3e6398666a1dd9586a529068cf", 38201358,
        "7fe254ce4d810d3dfc1602fcf6773fc588778e44c54dfa9886266cfecf10d8c1"),
    ("win32", (3, 12)): _wheel(
        "cp312", "win_amd64",
        "80/ab/bc60b841c8be56354bfad1b4c7b1f9b15ba92e4f2285f394b3a5dbaa27c7", 23973043,
        "b6a562b33bcbf0757c7b28c33b9166e095fa5451f9a4b38236018cf8a8d49380"),
    ("win32", (3, 13)): _wheel(
        "cp313", "win_amd64",
        "1e/bb/f3c05e127281989ca7bb792a1acdbe788757d8cf2b029caad14288c001b4", 23974670,
        "2aa586acd21154ed92c1d674d5da9b1b05e1dd9e2156627caf0ae42278423f02"),
    ("win32", (3, 14)): _wheel(
        "cp314", "win_amd64",
        "26/ed/c6dc48fc07fdbb83e78d2a659c8f97417def4b2e922a064078aa5a2b0428", 24685176,
        "db0f5d7f3a90869bbaf798a726a9fac5850e114a3cc317c2ae915698c52316ce"),
}
_OPENMVS_RELEASE: Final = "https://github.com/cdcseacave/openMVS/releases/download/v2.4.0/"
_OPENMVS: Final = {
    "linux": _openmvs("OpenMVS_Ubuntu_x64.zip", 165398013,
                      "7104ae1ddd6ca38fbca9e0e4a70b20af59e21e0b497eb7181c864fbf38ca8d00"),
    "win32": _openmvs("OpenMVS_Windows_x64.zip", 22363227,
                      "0c31660c15c9ebc4c106873cf67564d9570d404aef7a6403451da1b6178b2167"),
}
_WINDOWS: Final = Path("C:/Windows")
_RUNTIME: Final = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcomp140.dll",
                    "concrt140.dll")
_TOOLS: Final = ("InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "RefineMesh",
                 "TextureMesh")

_SETTINGS: Final[dict[Detail, dict[str, int | bool]]] = {
    Detail.PREVIEW: {"sift_size": 1000, "sift_features": 4096, "dense_size": 640,
                     "faces": 40_000, "refine": False, "texture_size": 2048,
                     "texture_level": 1},
    Detail.REDUCED: {"sift_size": 1600, "sift_features": 8192, "dense_size": 960,
                     "faces": 120_000, "refine": False, "texture_size": 4096,
                     "texture_level": 1},
    Detail.MEDIUM: {"sift_size": 1600, "sift_features": 8192, "dense_size": 1280,
                    "faces": 250_000, "refine": False, "texture_size": 4096,
                    "texture_level": 0},
    Detail.FULL: {"sift_size": 2048, "sift_features": 8192, "dense_size": 1600,
                  "faces": 500_000, "refine": True, "texture_size": 4096,
                  "texture_level": 0},
}

_NEEDS: Final = {Detail.PREVIEW: 4 * 1024**3, Detail.REDUCED: 4 * 1024**3,
                 Detail.MEDIUM: 6 * 1024**3, Detail.FULL: 8 * 1024**3}
"""Free memory each detail needs before it starts."""


class Step(StrEnum):
    """The worker's steps, in order, with the job stage and the percent span of each."""

    FEATURES = "features"
    MATCHING = "matching"
    MAPPING = "mapping"
    UNDISTORT = "undistort"
    INTERFACE = "interface"
    DENSIFY = "densify"
    MESH = "mesh"
    REFINE = "refine"
    TEXTURE = "texture"


_SPANS: Final = (
    (Step.FEATURES, Stage.MATCHING, 5.0, 15.0),
    (Step.MATCHING, Stage.MATCHING, 15.0, 28.0),
    (Step.MAPPING, Stage.RECONSTRUCTING, 28.0, 40.0),
    (Step.UNDISTORT, Stage.RECONSTRUCTING, 40.0, 42.0),
    (Step.INTERFACE, Stage.RECONSTRUCTING, 42.0, 43.0),
    (Step.DENSIFY, Stage.RECONSTRUCTING, 43.0, 68.0),
    (Step.MESH, Stage.RECONSTRUCTING, 68.0, 76.0),
    (Step.REFINE, Stage.TEXTURING, 76.0, 82.0),
    (Step.TEXTURE, Stage.TEXTURING, 82.0, 92.0),
)
_STEPS: Final = {step: (stage, low, high) for step, stage, low, high in _SPANS}


# This computer -----------------------------------------------------------------------------
def _memory() -> tuple[int, int] | None:
    """Physical memory as (total, available) bytes, or None when unknown."""
    if sys.platform == "win32":
        class _Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        ("total", ctypes.c_ulonglong), ("available", ctypes.c_ulonglong),
                        ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
                        ("virtual_total", ctypes.c_ulonglong),
                        ("virtual_free", ctypes.c_ulonglong),
                        ("extended", ctypes.c_ulonglong)]

        status = _Status()
        status.length = ctypes.sizeof(_Status)
        kernel = cast(Any, ctypes).windll.kernel32
        if not kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.total), int(status.available)
    try:
        fields = dict(line.split(":", 1) for line in
                      Path("/proc/meminfo").read_text(encoding="ascii").splitlines())
        return (int(fields["MemTotal"].split()[0]) * 1024,
                int(fields["MemAvailable"].split()[0]) * 1024)
    except (OSError, KeyError, ValueError):
        return None


def artifacts() -> tuple[Download, Download] | None:
    """The two files for this computer and Python, or None when it has no build."""
    wheel = _PYCOLMAP.get((sys.platform, sys.version_info[:2]))
    if wheel is None or computer.machine() != "x86_64":
        return None
    return wheel, _OPENMVS[sys.platform]


def _runtime_missing() -> bool:
    """Windows: OpenMVS needs the Microsoft Visual C++ 2015-2022 x64 runtime."""
    system = Path(os.environ.get("SYSTEMROOT") or _WINDOWS) / "System32"
    return not all((system / name).is_file() for name in _RUNTIME)


def _unsupported() -> str | None:
    if artifacts() is None:
        return "unsupported_platform"
    if sys.platform.startswith("linux"):
        version = computer.glibc()
        if version is None or version < _MIN_GLIBC:
            return "glibc_too_old"
    if sys.platform == "win32" and _runtime_missing():
        return "runtime_missing"
    memory = _memory()
    if memory is not None and memory[0] < MIN_MEMORY:
        return "insufficient_memory"
    return None


# Unpacking and the finished model ----------------------------------------------------------
def _unpack(wheel: Path, openmvs: Path, tools: Path) -> tuple[Path, Path]:
    """Extract only what the worker runs, as plain files inside ``tools``."""
    colmap_dir, openmvs_dir = tools / "pycolmap", tools / "openmvs"
    colmap_dir.mkdir(parents=True)
    openmvs_dir.mkdir()
    with zipfile.ZipFile(wheel) as package:
        package.extractall(colmap_dir)
    wanted = {name + (".exe" if sys.platform == "win32" else "") for name in _TOOLS}
    with zipfile.ZipFile(openmvs) as package:
        for entry in package.infolist():
            leaf = entry.filename.rsplit("/", 1)[-1]
            if entry.is_dir() or not (leaf in wanted or (
                    sys.platform == "win32" and leaf.lower().endswith(".dll"))):
                continue
            target = openmvs_dir / leaf
            with package.open(entry) as source, open(target, "xb") as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)
            target.chmod(0o700)
    missing = wanted - {path.name for path in openmvs_dir.iterdir()}
    if missing:
        raise EngineError("engine_not_ready", "The OpenMVS download lacks a program")
    return colmap_dir, openmvs_dir


def _align(size: int) -> int:
    return (size + 3) & ~3


def _jpeg(data: bytes, scale: float) -> bytes:
    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        picture = image.convert("RGB")
    if scale < 1:
        picture = picture.resize((max(1, int(picture.width * scale)),
                                  max(1, int(picture.height * scale))),
                                 Image.Resampling.LANCZOS)
    output = BytesIO()
    picture.save(output, "JPEG", quality=85, optimize=True)
    return output.getvalue()


def _bounds(document: dict[str, Any], blob: bytes) -> None:
    """Fill a missing POSITION min/max from the vertices."""
    import numpy as np

    accessors = cast(list[dict[str, Any]], document.get("accessors", []))
    views = cast(list[dict[str, Any]], document.get("bufferViews", []))
    for mesh in cast(list[dict[str, Any]], document.get("meshes", [])):
        for primitive in cast(list[dict[str, Any]], mesh.get("primitives", [])):
            index = cast(dict[str, int], primitive.get("attributes", {})).get("POSITION")
            if index is None:
                raise EngineError("model_invalid", "A mesh has no vertex positions")
            accessor = accessors[index]
            if accessor.get("min") is not None and accessor.get("max") is not None:
                continue
            if accessor.get("componentType") != 5126 or accessor.get("type") != "VEC3":
                raise EngineError("model_invalid", "Unexpected vertex format")
            view = views[int(accessor["bufferView"])]
            stride = int(view.get("byteStride", 12))
            start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
            count = int(accessor["count"])
            raw = np.frombuffer(blob, dtype=np.uint8, count=stride * (count - 1) + 12,
                                offset=start)
            rows = np.lib.stride_tricks.as_strided(raw, shape=(count, 12), strides=(stride, 1))
            points = np.ascontiguousarray(rows).view("<f4").reshape(count, 3)
            accessor["min"] = [float(value) for value in points.min(axis=0)]
            accessor["max"] = [float(value) for value in points.max(axis=0)]


def finish_model(source: Path, target: Path) -> Path:
    """Repack OpenMVS's GLB: JPEG textures inside the file, bounds set, at most 40 MiB.

    Textures are halved until the file fits; a model that cannot fit is refused.
    """
    data = source.read_bytes()
    if len(data) < 20 or data[:4] != b"glTF" or struct.unpack_from("<I", data, 4)[0] != 2:
        raise EngineError("model_invalid", "OpenMVS wrote no glTF 2.0 binary")
    json_length, json_type = struct.unpack_from("<II", data, 12)
    if json_type != 0x4E4F534A:
        raise EngineError("model_invalid", "The glTF file has no JSON chunk")
    document = cast(dict[str, Any], json.loads(data[20:20 + json_length]))
    rest = 20 + json_length
    blob = b""
    if rest + 8 <= len(data):
        blob_length, blob_type = struct.unpack_from("<II", data, rest)
        if blob_type == 0x004E4942:
            blob = data[rest + 8:rest + 8 + blob_length]
    document.pop("extras", None)
    for entries in document.values():  # OpenMVS names images by the work folder's path.
        for item in cast(list[object], entries if isinstance(entries, list) else []):
            if isinstance(item, dict):
                cast(dict[str, object], item).pop("name", None)
                cast(dict[str, object], item).pop("extras", None)
    views = cast(list[dict[str, Any]], document.get("bufferViews", []))
    _bounds(document, blob)
    pieces = [blob[int(view.get("byteOffset", 0)):int(view.get("byteOffset", 0))
                   + int(view["byteLength"])] for view in views]
    images = cast(list[dict[str, Any]], document.get("images", []))
    originals: list[bytes] = []
    for image in images:
        if "bufferView" in image:
            originals.append(pieces[int(image["bufferView"])])
            continue
        uri = str(image.get("uri", ""))
        file = (source.parent / uri).resolve()
        if not uri or uri.startswith("data:") or file.parent != source.parent.resolve():
            raise EngineError("model_invalid", "A texture is outside the model")
        originals.append(file.read_bytes())
        pieces.append(b"")
        views.append({"buffer": 0, "byteLength": 0})
        image.pop("uri")
        image["bufferView"] = len(views) - 1
    scale = 1.0
    while True:
        for image, original in zip(images, originals, strict=True):
            pieces[int(image["bufferView"])] = _jpeg(original, scale)
            image["mimeType"] = "image/jpeg"
        packed = bytearray()
        for view, piece in zip(views, pieces, strict=True):
            view["byteOffset"] = len(packed)
            view["byteLength"] = len(piece)
            packed += piece + b"\0" * (_align(len(piece)) - len(piece))
        document["buffers"] = [{"byteLength": len(packed)}]
        text = json.dumps(document, separators=(",", ":")).encode()
        text += b" " * (_align(len(text)) - len(text))
        total = 12 + 8 + len(text) + 8 + len(packed)
        if total <= _MAX_GLB:
            break
        if not images or scale < 0.2:
            raise EngineError("model_too_large", "The model is larger than 40 MiB")
        scale /= 2
    with open(target, "xb") as stream:
        stream.write(struct.pack("<III", 0x46546C67, 2, total))
        stream.write(struct.pack("<II", len(text), 0x4E4F534A) + text)
        stream.write(struct.pack("<II", len(packed), 0x004E4942) + bytes(packed))
    return target


# Process lifetime --------------------------------------------------------------------------
class _Job:
    """Windows: a kill-on-close job object, so the worker's tree ends with QuoteMem."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.handle = 0
        if sys.platform != "win32":
            return

        class _Limits(ctypes.Structure):
            _fields_ = [("basic", ctypes.c_byte * 64), ("io", ctypes.c_byte * 48),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

        kernel = cast(Any, ctypes).windll.kernel32
        kernel.CreateJobObjectW.restype = ctypes.c_void_p
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            return
        limits = _Limits()
        # JOBOBJECT_BASIC_LIMIT_INFORMATION.LimitFlags sits at offset 16 on 64-bit Windows.
        struct.pack_into("<I", limits.basic, 16, 0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel.SetInformationJobObject(ctypes.c_void_p(handle), 9, ctypes.byref(limits),
                                       ctypes.sizeof(limits))
        process_handle = cast(Any, process)._handle  # noqa: SLF001 - Popen's own handle.
        kernel.AssignProcessToJobObject(ctypes.c_void_p(handle), ctypes.c_void_p(process_handle))
        self.handle = handle

    def kill(self) -> None:
        if self.handle:
            cast(Any, ctypes).windll.kernel32.TerminateJobObject(ctypes.c_void_p(self.handle), 1)

    def close(self) -> None:
        if self.handle:
            cast(Any, ctypes).windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = 0


def _stop(process: subprocess.Popen[bytes], job: _Job) -> None:
    """Close the worker's pipe, then kill its whole tree if it has not left."""
    if process.stdin and not process.stdin.closed:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(STOP_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass
    if sys.platform == "win32":
        if job.handle:
            job.kill()
        else:  # No job object: the worker at least.
            process.kill()
    else:
        try:
            os.killpg(process.pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
    process.wait()


def _events(stream: IO[bytes]) -> Any:
    for raw in stream:
        try:
            event = cast(object, json.loads(raw))
        except ValueError:
            continue
        if isinstance(event, dict):
            yield cast(dict[str, object], event)


# The engine --------------------------------------------------------------------------------
class ColmapOpenMVS:
    """The Windows/Linux engine. One instance serves one data folder."""

    id: str | None = ENGINE_ID

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.root = data_dir / "engines" / ENGINE_ID
        self._lock = threading.Lock()
        self._installing: tuple[str, float] | None = None
        self._failed: str | None = None
        self._fetching: dict[str, Any] = {}

    def _ensure_root(self) -> None:
        ensure_private_directory(self.data_dir / "engines")
        ensure_private_directory(self.root)

    def state(self) -> EngineState:
        memory = _memory()
        common: dict[str, Any] = {"id": ENGINE_ID, "version": VERSION,
                                  "min_memory_bytes": MIN_MEMORY,
                                  "memory_bytes": memory[0] if memory else None}
        reason = _unsupported()
        if reason is not None:
            if reason == "glibc_too_old":
                common["min_glibc"] = ".".join(map(str, _MIN_GLIBC))
            return EngineState(state=EngineStatus.UNSUPPORTED, reason=reason, **common)
        files = cast(tuple[Download, Download], artifacts())
        missing = tuple(
            _shown(item, downloads.missing(self.root / item.name, item)) for item in files
            if not _complete(self.root / item.name, item))
        with self._lock:
            installing, failed, fetching = self._installing, self._failed, self._fetching
        if installing is not None:
            shown: dict[str, Any] = {"download": missing, **fetching}
            return EngineState(state=installing[0], percent=installing[1], **common, **shown)
        if not missing:
            return EngineState(state=EngineStatus.READY, **common)
        if failed is not None:
            return EngineState(state=EngineStatus.DOWNLOAD_FAILED, reason=failed, download=missing,
                               **common)
        return EngineState(state=EngineStatus.NEEDS_DOWNLOAD, download=missing, **common)

    def add_file(self, path: Path) -> str:
        """Take a file the user downloaded by hand: copied in only if it matches a pin.

        Returns the artifact's name.

        Raises:
            EngineError: ``checksum`` when it is not one of this computer's two files.
        """
        if _unsupported() is not None:
            raise EngineError("engine_not_ready", "This computer cannot run the engine")
        size = path.stat().st_size
        for item in cast(tuple[Download, Download], artifacts()):
            if item.size != size:
                continue
            self._ensure_root()
            part = downloads.partial(self.root / item.name)
            part.unlink(missing_ok=True)
            with open(path, "rb") as source, os.fdopen(
                    open_private_file(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb") as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)
            if downloads.matches(part, item):
                os.replace(part, self.root / item.name)
                with self._lock:
                    self._failed = None
                return item.name
            part.unlink(missing_ok=True)
        raise _install_error(InstallError.CHECKSUM)

    def install(self, progress: Callable[[str, float], None], cancel: threading.Event) -> None:
        """Download what is missing, resume partial files, then check both pins."""
        if _unsupported() is not None:
            raise EngineError("engine_not_ready", "This computer cannot run the engine")
        files = cast(tuple[Download, Download], artifacts())
        with self._lock:
            if self._installing is not None:
                raise EngineError("engine_not_ready", "The download is already running")
            self._installing, self._failed = (EngineStatus.DOWNLOADING, 0.0), None
            self._fetching = {}
        try:
            try:
                self._install(files, progress, cancel)
            except OSError as error:
                raise _install_error(InstallError.DISK_FULL if _full(error)
                                     else InstallError.NETWORK) from None
        except EngineError as error:
            with self._lock:
                self._failed = (error.code if error.code in INSTALL_ERROR_KINDS
                                else InstallError.NETWORK)
            raise
        finally:
            with self._lock:
                self._installing = None

    def _install(self, files: tuple[Download, Download], progress: Callable[[str, float], None],
                 cancel: threading.Event) -> None:
        """Each file is fetched whatever becomes of the other, so a retry has less to do."""
        self._ensure_root()
        wanted = [item for item in files if not downloads.matches(self.root / item.name, item)]
        for item in wanted:  # A complete file that fails its pin is fetched again.
            (self.root / item.name).unlink(missing_ok=True)
        kept = {item.name: item.size - downloads.missing(self.root / item.name, item)
                for item in wanted}
        total = sum(item.size for item in wanted)
        if shutil.disk_usage(self.root).free < total - sum(kept.values()) + _UNPACK:
            raise _install_error(InstallError.DISK_FULL)

        def report(now: downloads.Progress | None = None) -> None:
            if now is not None:
                kept[now.name] = now.received
            state = (EngineStatus.VERIFYING if now is not None and now.received == now.size
                     else EngineStatus.DOWNLOADING)
            received = sum(kept.values())
            percent = 100.0 * received / max(1, total)
            with self._lock:
                self._installing = (state, percent)
                self._fetching = {
                    "download": tuple(_shown(item, item.size) for item in wanted),
                    "received_bytes": received,
                    "bytes_per_second": None if now is None else now.rate,
                    "retry_in": None if now is None else now.retry_in}
            progress(state, percent)

        report()
        problems: list[Problem] = []
        for item in wanted:
            try:
                downloads.fetch(item, self.root / item.name, report=report,
                                cancelled=cancel.is_set)
            except DownloadError as error:
                problems.append(error.problem)
                if error.problem is Problem.CANCELLED:
                    break
        if problems:
            raise _install_error(InstallError(problems[-1]))

    def run(self, photos: Sequence[Path], work: Path, detail: Detail, progress: Progress,
            cancel: threading.Event, notes: Notes | None = None) -> Path:
        """Reconstruct in ``work`` and return ``work/model.glb``. Photos only: no video."""
        del notes
        started = time.monotonic()
        settings = _SETTINGS[detail]
        if _unsupported() is not None:
            raise EngineError("engine_not_ready", "This computer cannot run the engine")
        memory = _memory()
        if memory is not None and memory[1] < _NEEDS[detail]:
            raise EngineError("insufficient_memory", "Not enough free memory for this detail")
        if shutil.disk_usage(work).free < _RUN_DISK:
            raise EngineError("disk_full", "Not enough free disk space")
        wheel, openmvs = cast(tuple[Download, Download], artifacts())
        progress(Stage.PREPARING, 0.0, None)
        for item in (wheel, openmvs):  # Both pins, every run, before anything executes.
            if not downloads.matches(self.root / item.name, item):
                (self.root / item.name).unlink(missing_ok=True)
                raise EngineError("engine_not_ready", "The engine download is missing or "
                                  "damaged. Download it again")
        if cancel.is_set():
            raise EngineError("cancelled", "Cancelled")
        colmap_dir, openmvs_dir = _unpack(self.root / wheel.name, self.root / openmvs.name,
                                          work / "tools")
        images = photos[0].parent
        build = work / "build"
        build.mkdir()
        threads, environment = _worker_environment(_memory())
        plan = {"pycolmap": str(colmap_dir), "openmvs": str(openmvs_dir), "images": str(images),
                "names": [photo.name for photo in photos], "single_camera": _one_size(photos),
                "work": str(build), "threads": threads, "detail": settings}
        plan_path = work / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        progress(Stage.PREPARING, 5.0, None)
        mesh = self._work(plan_path, environment, progress, cancel, started)
        progress(Stage.CONVERTING, 92.0, None)
        model = finish_model(mesh, work / "model.glb")
        progress(Stage.CONVERTING, 97.0, None)
        return model

    def _work(self, plan: Path, environment: dict[str, str], progress: Progress,
              cancel: threading.Event, started: float) -> Path:
        try:
            process = subprocess.Popen(
                [sys.executable, "-I", str(_WORKER), str(plan)], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=plan.parent,
                env=environment, start_new_session=sys.platform != "win32",
                creationflags=0x00000200 if sys.platform == "win32" else 0,
            )
        except OSError as error:
            raise EngineError("helper_missing", "The engine program cannot start") from error
        job = _Job(process)
        deadline = started + RUN_SECONDS
        ended = threading.Event()
        expired = threading.Event()

        def watch() -> None:
            while not ended.wait(0.2):
                if cancel.is_set() or time.monotonic() > deadline:
                    if not cancel.is_set():
                        expired.set()
                    _stop(process, job)
                    return

        watcher = threading.Thread(target=watch, daemon=True, name="photo3d-colmap")
        watcher.start()
        outcome: dict[str, object] = {}
        retried: list[dict[str, object]] = []
        highest = 5.0
        try:
            assert process.stdout is not None
            for event in _events(process.stdout):
                kind = event.get("event")
                if kind in _ENDS:
                    outcome = event
                    continue
                if kind == _RETRY:
                    retried.append(_attempt(event, plan.parent))
                    continue
                span = _span(event) if kind == HelperEvent.PROGRESS else None
                fraction = event.get("fraction")
                if span is None or not isinstance(fraction, int | float):
                    continue
                stage, low, high = span
                percent = low + (high - low) * min(1.0, max(0.0, float(fraction)))
                if percent >= highest:
                    highest = percent
                    # After the depth maps, tools report only completion, with no image count.
                    eta = None
                    if 10 <= percent < _STEPS[Step.DENSIFY][2]:
                        eta = (time.monotonic() - started) * (100 - percent) / percent
                    progress(stage, percent, eta)
            process.wait()
        finally:
            ended.set()
            watcher.join()
            if process.poll() is None:
                _stop(process, job)
            job.close()
        if cancel.is_set():
            raise EngineError("cancelled", "Cancelled")
        if expired.is_set():
            raise EngineError("timeout", "The reconstruction took too long")
        if outcome.get("event") == HelperEvent.FAILED:
            raise _failure(outcome, plan, retried)
        mesh = outcome.get("mesh")
        if process.returncode != 0 or not isinstance(mesh, str):
            build = plan.parent / "build"
            raise EngineError("helper_crashed", "The engine stopped unexpectedly", detail={
                "stage": "worker", "exit": process.returncode, "retried": retried,
                "log": _clean(_tail(build / "colmap.log"), plan.parent)})
        return Path(mesh)


_RETRY: Final = "retry"
_FAILURES: Final = {
    "matching_failed": "COLMAP stopped while matching the photos. Try again",
    "densify_failed": "Building the dense point cloud failed. Try again, or use a lower "
                      "detail",
    "mesh_failed": "Building the surface mesh failed. Try again, or use a lower detail",
    "texture_failed": "Texturing the model failed. Try again, or use a lower detail",
}
"""Each failed step's job error and the sentence the console shows."""
_TOO_FEW: Final = ("Too few photos could be matched. Take more overlapping photos of the "
                   "place")


def _attempt(event: dict[str, object], work: Path) -> dict[str, object]:
    """A failed first attempt of a step that was run again, as service.log keeps it."""
    raw = event.get("log")
    lines = [str(line) for line in cast(list[object], raw)] if isinstance(raw, list) else []
    return {"step": event.get("step"), "tool": event.get("tool"), "exit": event.get("exit"),
            "log": _clean(lines, work)}


def _failure(event: dict[str, object], plan: Path,
             retried: list[dict[str, object]]) -> EngineError:
    """The job error of a step that failed, with what service.log keeps of its cause."""
    code = str(event.get("code"))
    if code not in _FAILURES:
        code = "reconstruction_failed"
    message = _FAILURES.get(code, "The engine could not build a model")
    if event.get("registered") is not None:  # Matched, but too few photos joined the model.
        message = _TOO_FEW
    raw = event.get("log")
    lines = [str(line) for line in cast(list[object], raw)] if isinstance(raw, list) else []
    return EngineError(code, message, detail={
        "stage": event.get("stage"), "tool": event.get("tool"), "exit": event.get("exit"),
        "error": event.get("error"), "registered": event.get("registered"),
        "photos": event.get("photos"), "retried": retried,
        "log": _clean(lines, plan.parent)})


def _tail(path: Path) -> list[str]:
    try:
        text = path.read_bytes()[-64 * 1024:].decode("utf-8", "replace")
    except OSError:
        return []
    return [line for line in text.splitlines() if line.strip()][-_TAIL:]


def _pathlike(word: str) -> bool:
    """A word with a path separator and letters (a counter such as ``[3/20]`` has none)."""
    return len(PureWindowsPath(word).parts) > 1 and word.lower() != word.upper()


def _clean(lines: Sequence[str], work: Path) -> list[str]:
    """Log lines safe for service.log.

    A word holding a path separator and a letter becomes ``<path>`` (``[3/20]`` stays).
    A word that is a photo's file name or stem becomes ``<name>``. The account name and
    the folders of the home and work paths become ``<name>`` wherever they appear.
    """
    private: set[str] = {part for folder in (Path.home(), work) for part in folder.parts
                         if len(part) > 2 and "/" not in part and "\\" not in part}
    try:
        plan = cast(dict[str, object], json.loads((work / "plan.json").read_text("utf-8")))
        names = [str(name) for name in cast(list[object], plan.get("names", []))]
    except (OSError, ValueError):
        names = []
    private.update(name for name in names if len(name) > 2)
    photos = {*names, *(Path(name).stem for name in names)}
    words = sorted(private, key=len, reverse=True)
    cleaned: list[str] = []
    for line in lines[-_TAIL:]:
        parts: list[str] = []
        for part in line.split():
            if _pathlike(part):
                parts.append("<path>")
            elif part.strip(".,:;()[]'\"") in photos:
                parts.append("<name>")
            else:
                parts.append(part)
        text = " ".join(parts)
        for word in words:
            text = text.replace(word, "<name>")
        cleaned.append(text[:300])
    return cleaned


def _worker_environment(memory: tuple[int, int] | None) -> tuple[int, dict[str, str]]:
    """At most 8 threads, 4 below 8 GB free: SIFT on the CPU takes about 0.33 GB a thread."""
    source = os.environ
    environment = {name: source[name] for name in (
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
        if name in source}
    cap = 4 if memory is not None and memory[1] < 8 * 1024**3 else 8
    try:
        limit = int(source.get("OMP_NUM_THREADS", "").partition(",")[0])
    except ValueError:
        limit = 0
    if limit > 0:
        cap = min(cap, limit)
    threads = max(1, min(cap, (os.cpu_count() or 2) - 1))
    environment["OMP_NUM_THREADS"] = str(threads)
    return threads, environment


def _one_size(photos: Sequence[Path]) -> bool:
    """Whether every photo has the same pixel size, as photos from one camera do."""
    from PIL import Image

    sizes: set[tuple[int, int]] = set()
    for photo in photos:
        try:
            with Image.open(photo) as image:
                sizes.add(image.size)
        except OSError as error:
            raise EngineError("photos_gone", "A photo cannot be read") from error
    return len(sizes) == 1


def _full(error: OSError) -> bool:
    import errno

    return error.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(error, "winerror", 0) == 112


_ENDS: Final = frozenset({HelperEvent.DONE, HelperEvent.FAILED})


def _span(event: dict[str, object]) -> tuple[Stage, float, float] | None:
    try:
        return _STEPS[Step(str(event.get("step")))]
    except ValueError:
        return None


def _shown(item: Download, size: int) -> DownloadItem:
    """``size`` bytes of a file, with its official address."""
    url = item.sources[0].url
    return DownloadItem(item.name, size, httpx.URL(url).host, url=url)


def _complete(path: Path, item: Download) -> bool:
    """Whether the file has its full size. ``run`` checks its bytes."""
    try:
        return path.stat().st_size == item.size
    except FileNotFoundError:
        return False


def _install_error(code: InstallError) -> EngineError:
    """An install failure with its code and the console's sentence for it."""
    if code is InstallError.NETWORK:
        return EngineError(code, "The download failed. Check the connection and retry")
    if code is InstallError.CHECKSUM:
        return EngineError(code, "The download did not match its pinned checksum. Retry")
    if code is InstallError.DISK_FULL:
        return EngineError(code, "Not enough free disk space for the engine")
    return EngineError(code, "Cancelled")


def engine(data_dir: Path) -> ColmapOpenMVS:
    """This data folder's COLMAP and OpenMVS engine (``engines.platform_engine``)."""
    return ColmapOpenMVS(data_dir)
