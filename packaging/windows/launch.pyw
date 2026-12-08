"""QuoteMem's desktop launcher on Windows: what QuoteMem.exe runs, with no console window.

QuoteMem.exe (packaging/windows/QuoteMem.cs) sits at the top of the unzipped folder and runs

    "<root>\\python\\pythonw.exe" -I "<root>\\launch.pyw" [option]

with its own arguments. pythonw.exe has no console. Each QuoteMem step runs on the bundled
node.exe and npm package (app\\integrations\\cli\\quotemem.mjs), hidden, with QUOTEMEM_LAUNCHER set
to this folder's QuoteMem.exe (the program the sign-in entry runs). Its output is added to
~\\.quotemem\\launch.log (cut when it passes 256 KiB).

Options (the leading "--" may be left out):

    (none)        start the service; when it is not set up yet open the setup page, else the
                  console. This is a double-click on QuoteMem.exe.
    signin        what the sign-in entry runs (`quotemem autostart on` writes it as
                  "<QuoteMem.exe>" signin; --autostart means the same): start the
                  service and open nothing; the setup page when it is not set up yet.
    --setup       the setup page ("QuoteMem Settings.exe" runs this).
    --open, --start, --stop   the quotemem commands of the same name.
    --remove      turn the sign-in start off, take QuoteMem out of the apps it connected, stop
                  the service and delete ~\\.quotemem\\runtime.json. Memories and settings stay; the
                  folder can be deleted afterwards. The sign-in start and the service of another
                  QuoteMem folder that still exists are left alone.
    --uninstall   ask first, then --remove ("Uninstall QuoteMem.exe" runs this).

A copy unzipped into a new folder takes over on its first start when the folder it replaces is
gone or holds an older version: the older copy's service is stopped, and the sign-in entry and the
app entries that pointed at it are pointed at this one. Two copies of one version each keep their
own entries.

When a step the user clicked fails, a message box says so, because a hidden program has no other
way to tell. A session without a desktop (a service, a task run without a sign-in) gets no box.
"""

from __future__ import annotations

import json
import ntpath
import os
import re
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

EXE = "QuoteMem.exe"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "QuoteMem"
# `quotemem start` exits 3 when QuoteMem is not set up yet (integrations/cli/open.mjs).
NOT_SET_UP = 3
# `quotemem setup --ui` exits 4 when it opened no browser window (integrations/cli/setup-ui.mjs).
NO_WINDOW = 4
COMMANDS = ("launch", "signin", "setup", "open", "start", "stop", "remove", "uninstall")
# Other spellings of a command.
ALIASES = {"autostart": "signin"}
# Apps whose entry `quotemem install <tool> --write` rewrites for a moved QuoteMem folder.
MOVABLE_APPS = ("workbuddy", "claude-desktop")
LOG_MAX_BYTES = 256 * 1024
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
USAGE = ("usage: QuoteMem.exe [--setup | --open | --start | --stop | signin | --remove | "
         "--uninstall]")

Node = Callable[[Sequence[str]], int]
Tell = Callable[[str, bool], None]
Ask = Callable[[str], bool]
ReadRun = Callable[[], str | None]


@dataclass(frozen=True)
class Layout:
    """Where everything is: the unzipped folder and the user's ~/.quotemem."""

    root: Path
    home: Path

    @property
    def exe(self) -> Path:
        return self.root / EXE

    @property
    def node(self) -> Path:
        return self.root / "node" / "node.exe"

    @property
    def cli(self) -> Path:
        return self.root / "app" / "integrations" / "cli" / "quotemem.mjs"

    @property
    def python(self) -> Path:
        return self.root / "python" / "python.exe"

    @property
    def data(self) -> Path:
        return self.home / ".quotemem"


def parse_args(argv: Sequence[str]) -> str:
    """The command; ValueError with the usage for anything else."""
    if not argv:
        return "launch"
    name = argv[0].lower().removeprefix("--")
    name = ALIASES.get(name, name)
    if len(argv) > 1 or name not in COMMANDS or name == "launch":
        raise ValueError(USAGE)
    return name


def node_command(layout: Layout, args: Sequence[str]) -> list[str]:
    """The bundled node.exe running the npm package's CLI with ``args``."""
    return [str(layout.node), str(layout.cli), *args]


def node_env(layout: Layout, env: Mapping[str, str]) -> dict[str, str]:
    """``env`` with QUOTEMEM_LAUNCHER naming this folder's QuoteMem.exe."""
    return {**env, "QUOTEMEM_LAUNCHER": str(layout.exe)}


def same_path(a: str | Path, b: str | Path) -> bool:
    """Whether two Windows paths name the same file (case and separators ignored)."""
    return ntpath.normcase(ntpath.normpath(str(a))) == ntpath.normcase(ntpath.normpath(str(b)))


def program_of(value: str) -> str:
    """The program a Run entry's command starts (its first word, quotes removed)."""
    text = value.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    return text.split(" ", 1)[0]


def read_run_value() -> str | None:
    """HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, value QuoteMem (Windows only)."""
    import winreg  # noqa: PLC0415 - Windows only

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, kind = winreg.QueryValueEx(key, RUN_VALUE)
    except FileNotFoundError:
        return None
    return str(value) if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else None


# --- a QuoteMem folder that moved -----------------------------------------------------------

def read_json(file: Path) -> dict[str, object]:
    """A JSON object file, or {} when it is missing or not an object."""
    try:
        doc: object = json.loads(file.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return cast("dict[str, object]", doc) if isinstance(doc, dict) else {}


def version_of(folder: str | Path) -> tuple[int, ...] | None:
    """The release numbers of the QuoteMem folder's bundle.json (0.5.1rc2 -> (0, 5, 1))."""
    value = read_json(Path(folder) / "bundle.json").get("version")
    match = re.match(r"\d+(?:\.\d+)*", value) if isinstance(value, str) else None
    return tuple(int(part) for part in match.group(0).split(".")) if match else None


def bundled(program: str, *names: str) -> str | None:
    """The QuoteMem folder of ``program`` when its path ends in ``names`` (a bundled node.exe
    or python.exe), else None."""
    parts = [part.lower() for part in ntpath.normpath(program).split("\\")]
    if len(parts) <= len(names) or parts[-len(names):] != [n.lower() for n in names]:
        return None
    folder = program
    for _ in names:
        folder = ntpath.dirname(folder)
    return folder


def replaced(folder: str, program: str, layout: Layout) -> bool:
    """Whether the QuoteMem folder ``folder`` (``program`` is the file of it an entry runs)
    hands its entries to this one: it is gone, or it holds an older version. A copy of the
    same or a newer version keeps them."""
    if same_path(folder, layout.root):
        return False
    if not os.path.exists(program):
        return True
    theirs, mine = version_of(folder), version_of(layout.root)
    return theirs is not None and mine is not None and theirs < mine


def earlier_copy(command: str, layout: Layout) -> bool:
    """Whether ``command`` is the node.exe of a QuoteMem folder this one replaces (replaced).
    A node installed some other way is not."""
    folder = bundled(command, "node", "node.exe")
    return folder is not None and replaced(folder, command, layout)


def other_copy(folder: str | None, program: str, layout: Layout) -> bool:
    """Whether ``program`` belongs to another QuoteMem folder, ``folder``, that still exists."""
    return folder is not None and not same_path(folder, layout.root) and os.path.exists(program)


def run_program(value: str | None) -> str | None:
    """The QuoteMem.exe a Run value starts, else None."""
    if value is None:
        return None
    program = program_of(value)
    return program if ntpath.basename(program).lower() == EXE.lower() else None


def service_python(layout: Layout) -> str:
    """The Python ~/.quotemem/runtime.json says the service runs on ("" when none)."""
    return str(read_json(layout.data / "runtime.json").get("python", "") or "")


def connected_apps(layout: Layout) -> list[dict[str, str]]:
    """The records of ~/.quotemem/connected.json (written by `quotemem install --write`)."""
    apps = read_json(layout.data / "connected.json").get("apps")
    if not isinstance(apps, list):
        return []
    found: list[dict[str, str]] = []
    for app in cast("list[object]", apps):
        if isinstance(app, dict):
            items = cast("dict[object, object]", app).items()
            found.append({str(k): v for k, v in items if isinstance(v, str)})
    return found


def take_over(layout: Layout, read_run: ReadRun, node: Node) -> list[str]:
    """Take over from a QuoteMem folder this one replaces (gone, or an older version): stop its
    service, then point the sign-in entry and the app entries at this folder."""
    notes: list[str] = []
    python = service_python(layout)
    folder = bundled(python, "python", "python.exe") if python else None
    if other_copy(folder, python, layout) and folder is not None:
        if replaced(folder, python, layout):
            code = node(["stop"])
            notes.append(f"the service of the older copy {folder} stopped (exit {code})")
        else:
            notes.append(f"the service runs from {folder}, a copy of the same or a newer "
                         "version; it is left alone")
    program = run_program(read_run())
    if program is not None and not same_path(program, layout.exe):
        if replaced(ntpath.dirname(program), program, layout):
            code = node(["autostart", "on"])
            notes.append(f"sign-in start moved from {program} (exit {code})")
        else:
            notes.append(f"the sign-in start runs {program}, a copy of the same or a newer "
                         "version; it is left alone")
    for app in connected_apps(layout):
        tool, file, command = app.get("tool"), app.get("file"), app.get("command", "")
        if tool in MOVABLE_APPS and file and earlier_copy(command, layout):
            code = node(["install", tool, "--write", f"--file={file}"])
            notes.append(f"{tool} entry moved from {command} (exit {code})")
    return notes


# --- remove ---------------------------------------------------------------------------------

def remove_runtime_record(layout: Layout) -> bool:
    """Delete ~/.quotemem/runtime.json when it names this folder's Python."""
    record = layout.data / "runtime.json"
    if same_path(service_python(layout), layout.python):
        record.unlink(missing_ok=True)
        return True
    return False


AUTOSTART_OFF = (("autostart", "off"), "turn the sign-in start off / 关闭开机启动")
APPS_OUT = (("install", "--remove", "--all", "--write"),
            "take QuoteMem out of the connected apps / 从已连接的应用中移除")
STOP = (("stop",), "stop the memory service / 停止记忆服务")


def remove(layout: Layout, read_run: ReadRun, node: Node) -> tuple[int, str]:
    """Undo what this QuoteMem folder set up on the computer; keep memories and settings.
    The sign-in start and the service of another QuoteMem folder that still exists (a newer
    copy, say) are that folder's and stay."""
    steps: list[tuple[tuple[str, ...], str]] = []
    kept: list[str] = []
    program = run_program(read_run())
    if program is not None and other_copy(ntpath.dirname(program), program, layout):
        kept.append(f"开机启动 / the sign-in start: {program}")
    else:
        steps.append(AUTOSTART_OFF)
    steps.append(APPS_OUT)
    python = service_python(layout)
    folder = bundled(python, "python", "python.exe") if python else None
    if other_copy(folder, python, layout):
        kept.append(f"记忆服务 / the memory service: {folder}")
    else:
        steps.append(STOP)
    failed = [what for args, what in steps if node(list(args)) != 0]
    remove_runtime_record(layout)
    others = ""
    if kept:
        lines = "\n".join(f"  - {item}" for item in kept)
        others = ("\n\n另一个 QuoteMem 文件夹仍在使用以下内容，保持不变 / "
                  f"Kept, because another QuoteMem folder uses them:\n{lines}")
    if failed:
        lines = "\n".join(f"  - {item}" for item in failed)
        return 1, ("QuoteMem 没能完成以下步骤 / QuoteMem could not:\n"
                   f"{lines}\n\n详情 / Details: {layout.data / 'launch.log'}{others}")
    return 0, ("QuoteMem 已从这台电脑移除：开机启动已关闭，"
               "应用里的 QuoteMem 条目已删除，服务已停止。"
               "现在可以删除这个文件夹。记忆和设置仍保存在 "
               f"{layout.data}（以及数据文件夹）。\n\n"
               "QuoteMem is removed from this computer: the sign-in start is off, the QuoteMem "
               "entries in your apps are gone and the service is stopped. You can delete this "
               f"folder now. Your memories and settings stay in {layout.data} (and the data "
               f"folder).{others}")


UNINSTALL_QUESTION = ("要把 QuoteMem 从这台电脑移除吗？"
                      "会关闭开机启动、删除应用里的 QuoteMem 条目，"
                      "并停止记忆服务。记忆和设置会保留。\n\n"
                      "Remove QuoteMem from this computer? This turns the sign-in start off, "
                      "takes QuoteMem out of your apps and stops the memory service. Your "
                      "memories and settings are kept.")


# --- running the steps ----------------------------------------------------------------------

def failure_text(step: str, code: int, log: Path) -> str:
    return (f"QuoteMem 未能完成“{step}”（退出码 {code}）。详情见：\n"
            f"QuoteMem could not {step} (exit code {code}). Details:\n{log}")


def no_window_text(log: Path) -> str:
    return ("QuoteMem 无法打开浏览器窗口来显示设置页面。"
            "请确认 Microsoft Edge（或其他浏览器）可以打开，然后再试一次。"
            f"详情见：\n{log}\n\n"
            "QuoteMem could not open a browser window for the setup page. Check that Microsoft "
            f"Edge (or another browser) opens, then try again. Details:\n{log}")


def _yes(_question: str) -> bool:
    return True


def run(command: str, layout: Layout, read_run: ReadRun, node: Node, tell: Tell,
        ask: Ask = _yes) -> int:
    """Carry out one launcher command; ``node`` runs one quotemem step, ``tell`` shows a box,
    ``ask`` asks a yes-or-no question."""
    log = layout.data / "launch.log"

    def step(args: Sequence[str], *, shown: bool) -> int:
        code = node(args)
        if code != 0 and shown:
            tell(failure_text(" ".join(args), code, log), True)
        return code

    def setup_page(*, shown: bool) -> int:
        code = node(["setup", "--ui"])
        if code == NO_WINDOW and shown:
            tell(no_window_text(log), True)
        elif code != 0 and shown:
            tell(failure_text("setup --ui", code, log), True)
        return code

    if command in ("launch", "signin"):
        clicked = command == "launch"
        for line in take_over(layout, read_run, node):
            with log.open("ab") as out:
                out.write(f"-- {line}\n".encode())
        code = node(["start"])
        if code == NOT_SET_UP:
            return setup_page(shown=clicked)
        if code != 0:
            if clicked:
                tell(failure_text("start", code, log), True)
            return code
        return step(["open"], shown=True) if clicked else 0
    if command == "setup":
        return setup_page(shown=True)
    if command == "open":
        return step(["open"], shown=True)
    if command in ("start", "stop"):
        return node([command])
    if command == "uninstall" and not ask(UNINSTALL_QUESTION):
        return 0
    code, text = remove(layout, read_run, node)
    tell(text, code != 0)
    return code


def _cut(log: Path) -> None:
    try:
        if log.stat().st_size > LOG_MAX_BYTES:
            log.write_bytes(log.read_bytes()[-LOG_MAX_BYTES // 2:])
    except OSError:
        pass


def hidden_node(layout: Layout) -> Node:
    """Run one quotemem step on the bundled node, hidden, its output added to launch.log."""
    log = layout.data / "launch.log"

    def node(args: Sequence[str]) -> int:
        command = node_command(layout, args)
        with log.open("ab") as out:
            out.write(f"== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(args)}\n".encode())
            out.flush()
            try:
                code = subprocess.run(command, cwd=layout.root, env=node_env(layout, os.environ),
                                      stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW,
                                      check=False).returncode
            except OSError as exc:
                out.write(f"could not run {command[0]}: {exc}\n".encode())
                code = -1
            out.write(f"== exit {code}\n".encode())
        return code

    return node


def has_desktop() -> bool:
    """Whether this process can show a window to someone: its window station is WinSta0."""
    if os.name != "nt":
        return False
    import ctypes  # noqa: PLC0415 - Windows only

    user32 = ctypes.windll.user32
    station = user32.GetProcessWindowStation()
    name = ctypes.create_unicode_buffer(256)
    needed = ctypes.c_ulong(0)
    uoi_name = 2
    if not user32.GetUserObjectInformationW(station, uoi_name, name, ctypes.sizeof(name),
                                            ctypes.byref(needed)):
        return False
    return name.value.lower() == "winsta0"


def message_box(log: Path) -> Tell:
    def tell(text: str, error: bool) -> None:
        with log.open("ab") as out:
            out.write(f"-- {'error' if error else 'note'}: {text}\n".encode())
        if has_desktop():
            import ctypes  # noqa: PLC0415 - Windows only

            icon = 0x10 if error else 0x40  # MB_ICONERROR, MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(None, text, "QuoteMem", icon)

    return tell


def question_box(log: Path) -> Ask:
    """A Yes/No box; where nobody can see one (no desktop) the answer is yes: the command was
    run on purpose."""

    def ask(text: str) -> bool:
        if not has_desktop():
            return True
        import ctypes  # noqa: PLC0415 - Windows only

        mb_yesno_question, idyes = 0x4 | 0x20, 6
        answer = ctypes.windll.user32.MessageBoxW(None, text, "QuoteMem", mb_yesno_question)
        with log.open("ab") as out:
            out.write(f"-- asked: {'yes' if answer == idyes else 'no'}\n".encode())
        return bool(answer == idyes)

    return ask


def main(argv: Sequence[str]) -> int:
    layout = Layout(root=Path(__file__).resolve().parent, home=Path.home())
    layout.data.mkdir(parents=True, exist_ok=True)
    log = layout.data / "launch.log"
    _cut(log)
    tell = message_box(log)
    with log.open("ab") as out:
        out.write(f"\n== {time.strftime('%Y-%m-%d %H:%M:%S')} QuoteMem.exe {' '.join(argv)} "
                  f"({layout.root})\n".encode())
    try:
        command = parse_args(argv)
    except ValueError as exc:
        tell(str(exc), True)
        return 2
    if not layout.node.is_file() or not layout.cli.is_file():
        tell("QuoteMem 文件夹不完整，请重新解压整个压缩包。\n"
             f"The QuoteMem folder is incomplete; unzip the whole download again.\n{layout.root}",
             True)
        return 2
    try:
        return run(command, layout, read_run_value, hidden_node(layout), tell,
                   question_box(log))
    except Exception:  # noqa: BLE001 - pythonw has nowhere else to report it
        with log.open("ab") as out:
            out.write(traceback.format_exc().encode())
        tell(failure_text(command, -1, log), True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
