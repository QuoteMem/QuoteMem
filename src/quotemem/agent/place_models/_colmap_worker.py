"""Build one textured mesh from a folder of photos with COLMAP and OpenMVS on the CPU.

QuoteMem runs this file by absolute path with isolated Python. It is a separate program,
so it never imports QuoteMem. Its only argument is a JSON plan written by
``place_models.colmap``. The plan names the verified pycolmap folder, the verified OpenMVS
folder, the photos, the work folder and the settings for one detail level.

It writes one JSON object per line to stdout:
``{"event": "progress", "step": <name>, "fraction": 0..1}`` while working,
``{"event": "done", "mesh": <path>, "registered": n}`` at the end, and
``{"event": "failed", "code": <code>}`` when the photos give no model.
Tool output goes to stderr, which QuoteMem discards.

The parent closes stdin to cancel the run, and stdin also closes when the parent dies.
Either way the worker cancels COLMAP, kills the running OpenMVS tool and exits.
"""

from __future__ import annotations

import collections
import ctypes
import importlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

_TAIL = 20
"""Lines of a failed tool's own log kept for the job log."""
_EXE = Path(sys.executable).suffix  # ".exe" on Windows, as the OpenMVS programs are named.
_child: subprocess.Popen[bytes] | None = None
_child_lock = threading.Lock()
_stopping = threading.Event()


def _emit(**event: object) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def _kill_child() -> None:
    with _child_lock:
        if _child is not None and _child.poll() is None:
            _child.kill()


def _watch_parent(token: Any) -> None:
    """End everything when the parent closes the pipe (cancel) or dies."""
    try:
        sys.stdin.buffer.read()
    finally:
        _stopping.set()
        token.cancel()
        _kill_child()
        os._exit(3)


def _die_with_parent() -> None:
    """Linux: the tool gets SIGKILL if this worker dies first (PR_SET_PDEATHSIG)."""
    prctl = getattr(ctypes.CDLL(None, use_errno=True), "prctl", None)
    if prctl is not None:
        prctl(1, signal.SIGKILL, 0, 0, 0)


_START_HOOK = _die_with_parent if hasattr(os, "fork") else None  # preexec_fn: POSIX only.


class _ToolFailed(Exception):
    """An OpenMVS program ended with an error; carries what the job log needs."""

    def __init__(self, step: str, tool: str, exit_code: int, tail: list[str]) -> None:
        super().__init__(tool)
        self.step, self.tool, self.exit_code, self.tail = step, tool, exit_code, tail


class _Stopped(Exception):
    """The run was cancelled."""


def _tool(binary: Path, args: Sequence[str], step: str, cwd: Path,
          environment: Mapping[str, str], threads: int, marker: bytes = b"",
          expected: int = 0) -> None:
    """Run one OpenMVS program; count ``marker`` lines of its log as progress.

    OpenMVS prints nothing to a redirected stdout. It writes ``<Tool>-<time>.log`` into its
    working folder (``cwd``), one line per finished item (such as one depth map), so the
    share of ``expected`` items done is the step's progress.
    """
    global _child
    if _stopping.is_set():
        raise _Stopped
    pattern = f"{binary.stem}-*.log"
    before = set(cwd.glob(pattern))
    with _child_lock:
        _child = subprocess.Popen(
            [str(binary), *args, "--max-threads", str(threads)], cwd=cwd,
            env={**environment, "OMP_NUM_THREADS": str(threads)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, preexec_fn=_START_HOOK,
        )
        process = _child
    log: Path | None = None
    offset, seen, pending = 0, 0, b""
    recent: collections.deque[bytes] = collections.deque(maxlen=_TAIL)
    while True:
        finished = process.poll() is not None
        if log is None:
            log = next((path for path in cwd.glob(pattern) if path not in before), None)
        if log is not None:
            with open(log, "rb") as stream:
                stream.seek(offset)
                chunk = stream.read()
            offset += len(chunk)
            *lines, pending = (pending + chunk).replace(b"\r", b"\n").split(b"\n")
            pending = pending[-256:]
            recent.extend(line for line in lines if line.strip())
            done = sum(1 for line in lines if marker and marker in line)
            if done and expected:
                seen += done
                _emit(event="progress", step=step, fraction=min(0.95, seen / expected))
        if finished:
            break
        time.sleep(0.5)
    code = process.wait()
    with _child_lock:
        _child = None
    if _stopping.is_set():
        raise _Stopped
    if pending.strip():
        recent.append(pending)
    if code != 0:
        raise _ToolFailed(step, binary.stem, code, [line.decode("utf-8", "replace")
                                                    for line in recent])
    _emit(event="progress", step=step, fraction=1.0)


def _retrying(binary: Path, args: Sequence[str], step: str, cwd: Path,
              environment: Mapping[str, str], threads: int, marker: bytes = b"",
              expected: int = 0) -> None:
    """Run a tool; after a failure run it once more, on half the threads.

    A step can fail for a passing reason the log cannot name reliably (memory, or a file
    an antivirus scanner briefly held; Windows words those messages in its own language),
    so every failed step gets one more try. A cancel or stop is never retried: `_tool`
    raises `_Stopped` for it. The first attempt is reported in a ``retry`` event.
    """
    try:
        _tool(binary, args, step, cwd, environment, threads, marker, expected)
    except _ToolFailed as failure:
        _emit(event="retry", step=step, tool=failure.tool, exit=failure.exit_code,
              log=failure.tail)
        time.sleep(2.0)
        _tool(binary, args, step, cwd, environment, max(1, threads // 2), marker, expected)


def _orient(np: Any, pycolmap: Any, rec: Any) -> None:
    """Put the model upright (+y up), the photographed side facing -z, one unit across.

    The photos carry no scale or GPS, so the size is nominal. "Up" is the mean of the
    cameras' image-up directions, which holds when most photos are taken upright.
    """
    images = [image for image in rec.images.values() if image.has_pose]
    ups: list[Any] = []
    centers: list[Any] = []
    for image in images:
        rotation = np.asarray(image.cam_from_world().rotation.matrix())
        ups.append(-rotation[1])  # The image's -y axis in world coordinates.
        centers.append(np.asarray(image.projection_center()).reshape(3))
    up = np.mean(ups, axis=0)
    up /= np.linalg.norm(up)
    points = np.array([point.xyz for point in rec.points3D.values()]).reshape(-1, 3)
    middle = np.median(points, axis=0) if len(points) else np.mean(centers, axis=0)
    toward = np.mean(centers, axis=0) - middle
    toward -= up * float(toward @ up)
    if np.linalg.norm(toward) < 1e-9:
        toward = np.cross(up, [1.0, 0.0, 0.0] if abs(up[0]) < 0.9 else [0.0, 0.0, 1.0])
    back = -toward / np.linalg.norm(toward)  # +Z points away from the cameras.
    side = np.cross(up, back)
    turn = np.stack([side, up, back])
    placed = (points - middle) @ turn.T if len(points) else np.zeros((1, 3))
    low, high = np.percentile(placed, 2, axis=0), np.percentile(placed, 98, axis=0)
    scale = 1.0 / max(float(np.max(high - low)), 1e-9)
    offset = -scale * np.array([(low[0] + high[0]) / 2, low[1], (low[2] + high[2]) / 2])
    shift = offset - scale * (turn @ middle)
    rec.transform(pycolmap.Sim3d(scale, pycolmap.Rotation3d(turn), shift))


def _largest(models: dict[int, Any]) -> Any:
    """The model with the most registered photos, or None."""
    return max(models.values(), key=lambda model: model.num_reg_images(), default=None)


def _colmap(pycolmap: Any, np: Any, plan: dict[str, Any], token: Any,
            step: Callable[[str, float], None]) -> tuple[Path | None, int]:
    work, images = Path(plan["work"]), Path(plan["images"])
    threads, detail = int(plan["threads"]), plan["detail"]
    database = work / "database.db"
    sparse, dense = work / "sparse", work / "dense"
    sparse.mkdir()
    cpu = pycolmap.Device.cpu
    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = threads
    extraction.use_gpu = False
    extraction.max_image_size = int(detail["sift_size"])
    extraction.sift.max_num_features = int(detail["sift_features"])
    # Domain-size pooling with affine shapes, plus guided matching, registers far more
    # photos without an EXIF focal length, at about twice the extraction time.
    extraction.sift.domain_size_pooling = True
    extraction.sift.estimate_affine_shape = True
    step("features", 0.0)
    # The photos carry no EXIF, so focal lengths are unknown. Photos of one size are taken
    # as one camera, so bundle adjustment refines a single shared focal length.
    mode = pycolmap.CameraMode.SINGLE if plan["single_camera"] else pycolmap.CameraMode.AUTO
    names = [str(name) for name in plan["names"]]
    pycolmap.extract_features(database, images, image_names=names, camera_mode=mode,
                              extraction_options=extraction, device=cpu,
                              cancellation_token=token)
    step("features", 1.0)
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = threads
    matching.use_gpu = False
    matching.guided_matching = True
    pycolmap.match_exhaustive(database, matching_options=matching, device=cpu,
                              cancellation_token=token)
    step("matching", 1.0)
    total = max(1, len(names))
    step("mapping", 0.0)
    added = [0]

    def placed() -> None:
        added[0] += 1
        step("mapping", min(0.9, added[0] / total))

    mapping = pycolmap.IncrementalPipelineOptions()
    mapping.num_threads = threads
    (sparse / "incremental").mkdir()
    best = _largest(pycolmap.incremental_mapping(
        database, images, sparse / "incremental", options=mapping,
        next_image_callback=placed, cancellation_token=token))
    if _stopping.is_set():
        raise _Stopped
    if best is None or best.num_reg_images() < 0.6 * total:
        # Global SfM keeps more photos when incremental mapping drops many, though its poses
        # are less reliable without focal lengths; take it only when it registers more.
        pipeline = pycolmap.GlobalPipelineOptions()
        pipeline.num_threads = threads
        (sparse / "global").mkdir()
        other = _largest(pycolmap.global_mapping(database, images, sparse / "global",
                                                 options=pipeline))
        if _stopping.is_set():
            raise _Stopped
        if other is not None and (best is None
                                  or other.num_reg_images() > best.num_reg_images()):
            best = other
    if best is None:
        return None, 0
    registered = int(best.num_reg_images())
    if registered < max(3, total // 2):
        return None, registered
    _orient(np, pycolmap, best)
    chosen = sparse / "oriented"
    chosen.mkdir()
    best.write(chosen)
    step("mapping", 1.0)
    undistort = pycolmap.UndistortCameraOptions()
    undistort.max_image_size = int(detail["sift_size"])
    pycolmap.undistort_images(dense, chosen, images, output_type="COLMAP",
                              undistort_options=undistort, num_threads=threads,
                              cancellation_token=token)
    if _stopping.is_set():
        raise _Stopped
    step("undistort", 1.0)
    return dense, registered


def _openmvs(tools: Path, dense: Path, plan: dict[str, Any], registered: int,
             environment: Mapping[str, str]) -> Path:
    detail, threads = plan["detail"], plan["threads"]
    common = ["-w", str(dense), "-v", "2"]
    _retrying(tools / f"InterfaceCOLMAP{_EXE}",
          ["-i", str(dense), "-o", "scene.mvs", "--image-folder", str(dense / "images"),
           *common], "interface", dense, environment, threads)
    _retrying(tools / f"DensifyPointCloud{_EXE}",
          ["-i", "scene.mvs", "-o", "scene_dense.mvs", "--resolution-level", "0",
           "--max-resolution", str(detail["dense_size"]), "--number-views", "5",
           "--tower-mode", "0", "--remove-dmaps", "1", *common], "densify", dense,
          environment, threads, b"Depth-map for image", 3 * registered)  # Three passes per photo.
    _retrying(tools / f"ReconstructMesh{_EXE}",
          ["-i", "scene_dense.mvs", "-o", "scene_mesh.mvs",
           "--target-face-num", str(detail["faces"]), *common], "mesh", dense, environment, threads)
    mesh = "scene_mesh.ply"
    if detail["refine"]:
        _retrying(tools / f"RefineMesh{_EXE}",
              ["-i", "scene_dense.mvs", "-m", mesh, "-o", "scene_refined.mvs",
               "--resolution-level", "1", "--max-face-area", "16", *common], "refine", dense,
              environment, threads)
        mesh = "scene_refined.ply"
    _retrying(tools / f"TextureMesh{_EXE}",
          ["-i", "scene_dense.mvs", "-m", mesh, "-o", "model.glb", "--export-type", "glb",
           "--max-texture-size", str(detail["texture_size"]), "--resolution-level",
           str(detail["texture_level"]), "--decimate", "1", "--global-seam-leveling", "0",
           "--local-seam-leveling", "0", *common], "texture", dense, environment, threads)
    return dense / "model.glb"


_MATCHING = "matching_failed"
_STEP_CODES = {"interface": "densify_failed", "densify": "densify_failed",
               "mesh": "mesh_failed", "refine": "texture_failed", "texture": "texture_failed"}
"""The job error of each OpenMVS step (the console contract's codes)."""


def _colmap_log(plan: dict[str, Any]) -> list[str]:
    """The last lines COLMAP wrote to this worker's stderr (``colmap.log``)."""
    path = Path(plan["work"]) / "colmap.log"
    try:
        lines = path.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return [line for line in lines if line.strip()][-_TAIL:]


def main(plan_path: str, environment: Mapping[str, str]) -> int:
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    # COLMAP logs to stderr; keep it in the work folder for a failure's last lines.
    errors = os.open(Path(plan["work"]) / "colmap.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     0o600)
    os.dup2(errors, 2)
    sys.path.insert(0, plan["pycolmap"])
    np: Any = importlib.import_module("numpy")
    pycolmap: Any = importlib.import_module("pycolmap")
    token: Any = pycolmap.CancellationToken()
    threading.Thread(target=_watch_parent, args=(token,), daemon=True).start()

    def step(name: str, fraction: float) -> None:
        if _stopping.is_set():
            raise _Stopped
        _emit(event="progress", step=name, fraction=fraction)

    try:
        try:
            dense, registered = _colmap(pycolmap, np, plan, token, step)
        except _Stopped:
            raise
        except Exception as error:  # noqa: BLE001 - any COLMAP failure ends the job.
            _emit(event="failed", code=_MATCHING, stage="matching", tool="colmap",
                  error=type(error).__name__, log=_colmap_log(plan))
            return 0
        if dense is None:
            _emit(event="failed", code=_MATCHING, stage="matching", registered=registered,
                  photos=len(plan["names"]), log=_colmap_log(plan))
            return 0
        mesh = _openmvs(Path(plan["openmvs"]), dense, plan, registered, environment)
    except _Stopped:
        return 3
    except _ToolFailed as failure:
        _emit(event="failed", code=_STEP_CODES[failure.step], stage=failure.step,
              tool=failure.tool, exit=failure.exit_code, log=failure.tail)
        return 0
    if not mesh.is_file():
        _emit(event="failed", code=_STEP_CODES["texture"], stage="texture",
              tool="TextureMesh", exit=0, log=[])
        return 0
    _emit(event="done", mesh=str(mesh), registered=registered)
    return 0


if __name__ == "__main__":
    status = main(sys.argv[1], os.environ.copy())
    sys.stdout.flush()
    os._exit(status)  # Skip interpreter teardown: the stdin watcher thread is still reading.
