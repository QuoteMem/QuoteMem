"""Smoke test of a built desktop bundle: start it the way the desktop app does, with no network.

Usage:
    python -I .github/ci/bundle_smoke.py --tree <tree> [--work <dir>] [--port <port>]
    python -I .github/ci/bundle_smoke.py --zip <QuoteMem-X.Y.Z-windows-x64.zip> [--work <dir>]

<tree> is what packaging/build_bundle.py built: the QuoteMem folder on Windows, or
QuoteMem.app/Contents/Resources on macOS. With --zip the release zip is first unpacked into a
folder whose name holds a space and Chinese characters, after checking that every entry is in
one QuoteMem folder and has an ASCII name; the unpacked folder is then tested.

Run it with a Python other than the bundle's, so that "nothing of the bundle is left running"
means what it says. Every step runs in a new home folder in --work (HOME and USERPROFILE point
there), so no real profile, app configuration or sign-in entry is read or changed. Checks:

1. bundle.json names the version that the bundled Python and the Node command line print.
2. server_smoke.py passes with the bundled Python (`quotemem check`, `serve` and its HTTP API).
3. `quotemem start` before any setup exits 3 and starts nothing.
4. After `setup --yes` checks and saves the local stub provider, `quotemem start`
   exits 0, /agent/ready answers 200 and the service lock records the bundle's runtime.
5. The MCP server a desktop app starts (`node quotemem.mjs mcp` with QUOTEMEM_AUTO=0) lists its
   8 tools, quotemem_add among them, and quotemem_search answers.
6. `quotemem stop` exits 0 and no program of the bundle is left running.
7. On Windows, when the folder has the launchers: QuoteMem.exe, "QuoteMem Settings.exe" and
   "Uninstall QuoteMem.exe" are GUI programs (no console window), and `QuoteMem.exe --start`
   and `--stop` do steps 4 and 6 both directly and through a symbolic link.

It prints one line per check and exits 1 at the first failure.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections.abc import Sequence
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, TextIO

# -I leaves this script's folder off sys.path; server_smoke.py is next to it.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import server_smoke  # noqa: E402

WINDOWS = os.name == "nt"
OUTPUT_TAIL = server_smoke.OUTPUT_TAIL
# `quotemem start` exits 3 when QuoteMem is not set up yet (integrations/cli/open.mjs).
NOT_SET_UP = 3
TOOLS = 8
# The folder name the zip is unpacked into: a space and Chinese characters, as a user's may have.
UNPACK_NAME = "解压 测试"
ZIP_FOLDER = "QuoteMem"
LAUNCHERS = ("QuoteMem.exe", "QuoteMem Settings.exe", "Uninstall QuoteMem.exe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
IMAGE_SUBSYSTEM_WINDOWS_GUI = 2


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"BUNDLE SMOKE FAIL: {message}")
    print(f"ok: {message}", flush=True)


def note(message: str) -> None:
    print(f"   {message}", flush=True)


# --- the zip --------------------------------------------------------------------------------

def zip_problems(names: Sequence[str]) -> list[str]:
    """What is wrong with the zip's entry names: every entry must be inside one QuoteMem folder,
    have an ASCII name (Windows' own unzip reads names in the console code page) and stay inside
    that folder."""
    problems: list[str] = []
    for name in names:
        if not name.startswith(f"{ZIP_FOLDER}/"):
            problems.append(f"{name} is not inside {ZIP_FOLDER}/")
        if not name.isascii():
            problems.append(f"{name} is not an ASCII name")
        if name.startswith("/") or "\\" in name or ".." in name.split("/"):
            problems.append(f"{name} leaves the folder")
    for launcher in (*LAUNCHERS, "README.txt"):
        if f"{ZIP_FOLDER}/{launcher}" not in names:
            problems.append(f"{ZIP_FOLDER}/{launcher} is missing")
    return problems


def unpack(archive: Path, work: Path) -> Path:
    """Unpack the release zip under work/<UNPACK_NAME>/<zip stem>/; return its QuoteMem folder."""
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        problems = zip_problems(names)
        check(not problems, f"{archive.name}: {len(names)} entries, all in one {ZIP_FOLDER} folder "
              "with ASCII names" + (f" ({'; '.join(problems[:5])})" if problems else ""))
        target = work / UNPACK_NAME / archive.stem
        zf.extractall(target)
    return target / ZIP_FOLDER


# --- the bundle -----------------------------------------------------------------------------

class Bundle:
    """Paths of one built tree (Windows or macOS layout)."""

    def __init__(self, tree: Path) -> None:
        self.tree = tree
        if (tree / "python" / "python.exe").is_file():
            self.python = tree / "python" / "python.exe"
            self.node = tree / "node" / "node.exe"
        else:
            self.python = tree / "python" / "bin" / "python3"
            self.node = tree / "node" / "bin" / "node"
        self.cli = tree / "app" / "integrations" / "cli" / "quotemem.mjs"
        self.record: dict[str, Any] = json.loads((tree / "bundle.json").read_text("utf-8"))

    @property
    def version(self) -> str:
        return str(self.record.get("version"))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def clean_env(home: Path, port: int) -> dict[str, str]:
    """This process's environment without QuoteMem or provider settings, with a new home."""
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("QUOTEMEM_", "OPENAI_", "DASHSCOPE_"))}
    env.update({"HOME": str(home), "USERPROFILE": str(home),
                "QUOTEMEM_URL": f"http://127.0.0.1:{port}"})
    return env


def setup(bundle: Bundle, env: dict[str, str], home: Path, stub_url: str, data: Path) -> None:
    """Run the first key check once. A saved file alone does not mean the check finished."""
    settings = home / ".quotemem" / "service.env"
    check(not settings.exists(), "first setup starts with no saved settings")
    command = [bundle.node, bundle.cli, "setup", "--yes", "--preset", "custom",
               "--chat-url", stub_url, "--chat-model", "stub-chat",
               "--chat-structured-output", "json_object", "--embed-url", stub_url,
               "--embed-model", "stub-embed"]
    code, said = run(command, {**env, "QUOTEMEM_CHAT_API_KEY": "stub-key",
                              "QUOTEMEM_EMBED_API_KEY": "stub-key"})
    check(code == 0 and "Key works." in said and settings.is_file(),
          f"first setup checks and saves settings (exit {code}, saved={settings.is_file()})"
          + ("" if code == 0 and "Key works." in said else f" {said[-OUTPUT_TAIL:]!r}"))
    # Keep the actual saved provider settings. Only add the headless test options.
    with settings.open("a", encoding="utf-8") as stream:
        stream.write(f"\nQUOTEMEM_TRAY=off\nQUOTEMEM_DATA_DIR={data}\n")


def run(command: Sequence[str | Path], env: dict[str, str],
        timeout: float = 240) -> tuple[int, str]:
    started = time.monotonic()
    done = subprocess.run([str(part) for part in command], env=env, capture_output=True,
                          timeout=timeout, creationflags=NO_WINDOW)
    output = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    note(f"{Path(str(command[0])).name} {' '.join(str(p) for p in command[1:][-1:])}: exit "
         f"{done.returncode} in {time.monotonic() - started:.1f} s")
    return done.returncode, output


def ready(port: int) -> int:
    request = server_smoke._request  # pyright: ignore[reportPrivateUsage]
    status, _, _ = request(f"http://127.0.0.1:{port}/agent/ready")
    return status


def lock_of(home: Path) -> dict[str, Any]:
    try:
        found = json.loads((home / ".quotemem" / "service.lock").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def running_in(tree: Path) -> list[str]:
    """Processes running a program of the tree (not this one)."""
    me = os.getpid()
    if WINDOWS:
        script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-CimInstance Win32_Process"
                  " | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith("
                  "$env:QM_TREE, [StringComparison]::OrdinalIgnoreCase) }"
                  " | ForEach-Object { [string]$_.ProcessId + ' ' + $_.ExecutablePath }")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                               script], env={**os.environ, "QM_TREE": str(tree) + "\\"},
                              capture_output=True, timeout=120, creationflags=NO_WINDOW)
        lines = done.stdout.decode("utf-8", "replace").splitlines()
    else:
        done = subprocess.run(["ps", "-Ao", "pid=,command="], capture_output=True, timeout=60)
        lines = programs_in(done.stdout.decode("utf-8", "replace"), tree)
    return [line.strip() for line in lines
            if line.strip() and line.split()[0] != str(me)]


def programs_in(listing: str, tree: Path) -> list[str]:
    """The lines of `ps -Ao pid=,command=` whose program is a file of the tree: not a shell or
    this test, whose arguments name the tree too."""
    found: list[str] = []
    for line in listing.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].startswith(str(tree) + "/"):
            found.append(line)
    return found


def settled(tree: Path, seconds: float = 20) -> list[str]:
    """What still runs from the tree after up to ``seconds`` (a stopped service drains first)."""
    deadline = time.monotonic() + seconds
    left = running_in(tree)
    while left and time.monotonic() < deadline:
        time.sleep(1)
        left = running_in(tree)
    return left


def pe_subsystem(program: Path) -> int:
    """The Subsystem field of a Windows program's optional header (2: GUI, 3: console)."""
    data = program.read_bytes()
    offset = int.from_bytes(data[0x3C:0x40], "little")
    if data[:2] != b"MZ" or data[offset:offset + 4] != b"PE\0\0":
        return -1
    return int.from_bytes(data[offset + 24 + 68:offset + 24 + 70], "little")


class Mcp:
    """A session with the MCP server: one JSON message a line on its input and output."""

    def __init__(self, command: Sequence[str | Path], env: dict[str, str]) -> None:
        self.process = subprocess.Popen(
            [str(part) for part in command], env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", creationflags=NO_WINDOW)
        self.errors: list[str] = []
        stderr: TextIO | None = self.process.stderr
        assert stderr is not None
        threading.Thread(target=lambda: self.errors.extend(stderr), daemon=True).start()
        self.next_id = 0

    def send(self, document: dict[str, Any]) -> None:
        stdin = self.process.stdin
        assert stdin is not None
        stdin.write(json.dumps(document) + "\n")
        stdin.flush()

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                   "params": params or {}})
        stdout = self.process.stdout
        assert stdout is not None
        while True:
            line = stdout.readline()
            if not line:
                raise SystemExit("BUNDLE SMOKE FAIL: the MCP server closed its output: "
                                 + "".join(self.errors)[-OUTPUT_TAIL:])
            try:
                document = json.loads(line)
            except ValueError:
                continue
            if isinstance(document, dict) and document.get("id") == self.next_id:
                return document

    def close(self) -> None:
        stdin = self.process.stdin
        if stdin is not None:
            stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def mcp_check(bundle: Bundle, env: dict[str, str]) -> None:
    session = Mcp([bundle.node, bundle.cli, "mcp"], {**env, "QUOTEMEM_AUTO": "0"})
    try:
        started = time.monotonic()
        init = session.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "bundle-smoke", "version": "1"}})
        check("result" in init, f"the MCP server initializes ({time.monotonic() - started:.2f} s)")
        session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listed = session.call("tools/list").get("result") or {}
        names = sorted(tool.get("name", "") for tool in listed.get("tools", []))
        check(len(names) == TOOLS and "quotemem_add" in names and "quotemem_search" in names,
              f"the MCP server lists {TOOLS} tools including quotemem_add: {', '.join(names)}")
        deadline = time.monotonic() + 60
        while True:
            result = session.call("tools/call", {"name": "quotemem_search",
                                                 "arguments": {"query": "我住在哪里？"}})
            answer = result.get("result") or {}
            if not answer.get("isError") or time.monotonic() > deadline:
                break
            time.sleep(2)
        text = "".join(part.get("text", "") for part in answer.get("content", [])
                       if isinstance(part, dict))
        check(not answer.get("isError"), f"quotemem_search answers ({text[:80]!r})")
    finally:
        session.close()


def start_and_stop(bundle: Bundle, env: dict[str, str], home: Path, port: int,
                   start: Sequence[str | Path], stop: Sequence[str | Path], how: str) -> None:
    code, output = run(start, env)
    check(code == 0, f"{how} start exits 0 once the service serves ({output[-OUTPUT_TAIL:]!r})")
    check(ready(port) == 200, "/agent/ready answers 200")
    lock = lock_of(home)
    check(lock.get("runtime") == "bundle",
          f"the service runs on the bundle's Python (lock runtime={lock.get('runtime')!r})")
    check(bool(running_in(bundle.tree)), "the process check sees the service run from the bundle")
    if how == "quotemem":
        mcp_check(bundle, env)
    code, output = run(stop, env)
    check(code == 0, f"{how} stop exits 0 ({output[-OUTPUT_TAIL:]!r})")
    left = settled(bundle.tree)
    check(not left, "nothing of the bundle is left running" + (f": {left}" if left else ""))


def smoke(tree: Path, work: Path, port: int) -> None:
    bundle = Bundle(tree)
    check(bundle.python.is_file() and bundle.node.is_file() and bundle.cli.is_file(),
          f"the tree has its Python, Node and command line ({tree})")
    licenses = tree / "LICENSES/python-packages"
    anyascii = licenses / "anyascii-0.3.3/licenses/LICENSE"
    check("ISC License" in anyascii.read_text("utf-8"), "AnyAscii licence is in the bundle")
    notice = (licenses / f"quotemem-{bundle.version}/licenses/NOTICE").read_text("utf-8")
    check("places/paving.webp" in notice and "places/town.webp" in notice,
          "the bundle credits both Place textures")
    check(not running_in(tree), "nothing of the bundle runs before the test")
    home = work / "用户 home"
    env = clean_env(home, port)
    home.mkdir(parents=True, exist_ok=True)

    code, said = run([bundle.python, "-I", "-X", "utf8", "-m", "quotemem", "--version"], env)
    check(code == 0 and said.endswith(bundle.version),
          f"the bundled Python runs quotemem {bundle.version} ({said!r})")
    code, said = run([bundle.node, bundle.cli, "--version"], env)
    check(code == 0 and said.endswith(bundle.version),
          f"the bundled Node CLI is {bundle.version} ({said!r})")
    # -X utf8: the runner's Python prints the bundle path, which holds CJK, and a Windows
    # runner's ANSI code page (cp1252) cannot encode it; -I ignores PYTHONIOENCODING.
    code, said = run([sys.executable, "-I", "-X", "utf8",
                      Path(__file__).with_name("server_smoke.py"), "--python", bundle.python],
                     env, timeout=900)
    check(code == 0 and "SMOKE OK" in said, "server_smoke.py passes with the bundled Python"
          + ("" if code == 0 else f": {said[-OUTPUT_TAIL:]}"))

    code, said = run([bundle.node, bundle.cli, "start"], env)
    check(code == NOT_SET_UP, f"start before setup exits {NOT_SET_UP} ({said[-OUTPUT_TAIL:]!r})")
    check(not settled(tree, 3), "start before setup starts nothing")

    stub = ThreadingHTTPServer(("127.0.0.1", 0), server_smoke.StubProvider)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    try:
        stub_url = f"http://127.0.0.1:{stub.server_address[1]}/v1"
        setup(bundle, env, home, stub_url, work / "数据 data")
        start_and_stop(bundle, env, home, port, [bundle.node, bundle.cli, "start"],
                       [bundle.node, bundle.cli, "stop"], "quotemem")
        exe = tree / LAUNCHERS[0]
        if WINDOWS and exe.is_file():
            for name in LAUNCHERS:
                check(pe_subsystem(tree / name) == IMAGE_SUBSYSTEM_WINDOWS_GUI,
                      f"{name} is a GUI program (no console window)")
            start_and_stop(bundle, env, home, port, [exe, "--start"], [exe, "--stop"],
                           "QuoteMem.exe")
            # A portable install can share its links folder with unrelated files.
            with tempfile.TemporaryDirectory(dir=work) as links:
                link = Path(links) / exe.name
                link.symlink_to(exe.resolve())
                (link.parent / "launch.pyw").write_text("raise SystemExit(1)\n", encoding="utf-8")
                start_and_stop(bundle, env, home, port, [link, "--start"], [link, "--stop"],
                               "QuoteMem.exe through a symbolic link")
    finally:
        stub.shutdown()


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="smoke test of a built desktop bundle")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--tree", type=Path, help="a built bundle tree")
    which.add_argument("--zip", type=Path, help="the Windows release zip")
    parser.add_argument("--work", type=Path, help="a folder for the test (default: a new one)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BUNDLE_SMOKE_PORT") or 0),
                        help="the service port (default: BUNDLE_SMOKE_PORT, else a free one)")
    args = parser.parse_args(argv)
    work: Path = args.work or Path(tempfile.mkdtemp(prefix="qm-bundle-"))
    work.mkdir(parents=True, exist_ok=True)
    tree = unpack(args.zip.resolve(), work) if args.zip else args.tree.resolve()
    smoke(tree, work, args.port or free_port())
    if args.zip:
        shutil.rmtree(work / UNPACK_NAME, ignore_errors=True)
    print("BUNDLE SMOKE OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
