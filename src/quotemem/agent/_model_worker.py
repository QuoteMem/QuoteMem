"""Supervise one llama-server with the lifetime of a pipe from QuoteMem.

Run by absolute path with isolated Python. One line goes back to the service: the port the
server listens on, or ``failed`` and why the server did not start. The server gets no pipe
handle whose presence could mask parent EOF.

The server is QuoteMem's pinned archive, unpacked afresh for every start, or a program of
the person's own. A worker ended by force, as when the computer shuts down, cannot remove what
it unpacked. The next start does.
"""

from __future__ import annotations

import collections
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterable
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO

_DLL_MISSING = 0xC0000135  # STATUS_DLL_NOT_FOUND, the exit code of a program Windows cannot load.
_SHOWN = 300
# The server can print the loopback name for its IPv4 listener. Only the port is used.
_LISTENING = re.compile(rb"\blistening on http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?(?:\s|$)")
_HELD = "in-use"  # Locked in every unpacked folder for as long as its worker lives.
_UNPACKING_SECONDS = 3600  # Far longer than a worker needs from the empty folder to its lock.


def _hold(mark: BinaryIO) -> bool:
    """Lock ``mark`` unless another worker has it. The system lets go when a worker ends."""
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(mark.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(mark, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _sweep(cache: Path) -> None:
    """Remove the unpacked folders whose workers are gone. Several services may share ``cache``."""
    for directory in cache.glob("tmp" + "?" * 8):
        try:
            with (directory / _HELD).open("r+b") as mark:
                # Still empty: its worker is between creating the mark and locking it.
                gone = _hold(mark) and bool(mark.read(1))
        except FileNotFoundError:
            # Unpacked before this mark existed, or only just created.
            gone = (any(directory.rglob("llama-server*"))
                    and time.time() - directory.stat().st_mtime > _UNPACKING_SECONDS)
        except OSError:
            continue
        if gone:
            shutil.rmtree(directory, ignore_errors=True)


def _program(server: Path, stack: ExitStack) -> Path:
    if server.name.endswith((".zip", ".tar.gz")):
        _sweep(server.parent)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=server.parent)))
        mark = stack.enter_context((directory / _HELD).open("wb", buffering=0))
        _hold(mark)
        mark.write(b"1")
        if server.suffix == ".zip":
            with zipfile.ZipFile(server) as package:
                package.extractall(directory)
            return directory / "llama-server.exe"
        with tarfile.open(server) as package:
            package.extractall(directory, filter="data")
        return next(directory.glob("*/llama-server"))
    return server


def explain(lines: Iterable[str], code: int, hidden: Iterable[Path] = ()) -> str:
    """Why a server ended before it listened, from what the system or the server printed.

    Folder names in ``hidden`` are left out.
    """
    lines = [line for raw in lines if (line := raw.strip())]
    versions = [line.split("version `", 1)[1].split("'", 1)[0] for line in lines
                if "version `" in line and "' not found" in line]
    if versions:
        return ("the system libraries here are too old for it. It needs "
                + ", ".join(dict.fromkeys(versions)))
    for line in lines:
        _, found, rest = line.partition("error while loading shared libraries: ")
        if found:
            library = rest.split(":", 1)[0]
            hint = ". On Ubuntu, install libgomp1" if library == "libgomp.so.1" else ""
            return f"a system library is missing: {library}{hint}"
    if code & 0xFFFFFFFF == _DLL_MISSING:
        return "a Windows library is missing. Install the Microsoft Visual C++ x64 runtime"
    if code < 0:
        return f"the system stopped it (signal {-code}). Check the free memory"
    errors = [line for line in lines if "error" in line.lower()] or lines
    said = errors[-1] if errors else "it said nothing"
    for folder in hidden:
        said = said.replace(str(folder) + os.sep, "")
    return f"it ended with code {code}: {said[:_SHOWN]}"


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


def _answer(line: str) -> None:
    print(line.replace("\n", " "), flush=True)


def run(server: Path, arguments: list[str]) -> None:
    """Start the server with ``arguments`` until the pipe closes; none only tries it."""
    with ExitStack() as stack:
        binary = _program(server, stack)
        tail: collections.deque[str] = collections.deque(maxlen=60)
        announced = not arguments
        try:
            child = stack.enter_context(subprocess.Popen(
                [str(binary), *(arguments or ["--version"])], cwd=binary.parent,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                close_fds=True,
            ))
        except OSError as error:
            return _answer(f"failed it cannot be run here: {error.strerror}")
        threading.Thread(target=_watch, args=(child,), daemon=True).start()
        assert child.stdout is not None
        for raw in child.stdout:
            if not announced and (match := _LISTENING.search(raw)):
                port = int(match[1])
                if 0 < port <= 65535:
                    _answer(str(port))
                    announced = True
            tail.append(raw.decode("utf-8", "replace"))
        code = child.wait()
        if not announced or (not arguments and code):
            _answer(f"failed:{code} " + explain(tail, code, (binary.parent, *(
                Path(value).parent for value in arguments[1:2]))))
        elif not arguments:
            _answer("0")


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2:])
