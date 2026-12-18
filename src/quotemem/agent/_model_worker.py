"""Supervise one llama-server with the lifetime of a pipe from QuoteMem.

Run by absolute path with isolated Python. Only the selected port goes back to
the service. The server gets no pipe handle whose presence could mask parent EOF.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path


def _unpack(archive: Path, directory: Path) -> Path:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as package:
            package.extractall(directory)
        return directory / "llama-server.exe"
    with tarfile.open(archive) as package:
        package.extractall(directory, filter="data")
    return next(directory.glob("*/llama-server"))


def _watch(server: subprocess.Popen[bytes]) -> None:
    try:
        os.read(0, 1)
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


def run(archive: Path, weights: Path, model: str) -> None:
    """Extract into a fresh directory every time, including offline starts."""
    with tempfile.TemporaryDirectory(dir=archive.parent) as temporary:
        binary = _unpack(archive, Path(temporary))
        threads = str(min(os.cpu_count() or 1, 8))
        args = [
            str(binary), "-m", str(weights), "--alias", model, "--host", "127.0.0.1",
            "--port", "0", "--embedding", "--pooling", "last", "--no-webui", "--no-slots",
            "--parallel", "1", "-c", "8192", "-b", "8192", "-ub", "8192",
            "--threads", threads, "--threads-batch", threads, "--no-warmup",
        ]
        with subprocess.Popen(
            args, cwd=binary.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, close_fds=True,
        ) as server:
            threading.Thread(target=_watch, args=(server,), daemon=True).start()
            assert server.stdout is not None
            announced = False
            for line in server.stdout:
                if not announced and b"listening on http://127.0.0.1:" in line:
                    port = line.split(b"http://127.0.0.1:")[1].split()[0].rstrip(b"/")
                    try:
                        number = int(port)
                    except ValueError:
                        continue
                    print(number, flush=True)
                    announced = True


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
