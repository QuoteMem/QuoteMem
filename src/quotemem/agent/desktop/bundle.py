"""The desktop build and updater check the same unpacked programs."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import cast

RUNTIMES = {
    "macos-arm64": ("python/bin/python3", "node/bin/node"),
    "windows-x64": ("python/python.exe", "node/node.exe"),
}
_IMPORTS = ("quotemem", "numpy", "cryptography", "sqlalchemy", "pandas", "uvicorn")
_MAX_ENTRIES = 100_000
_MAX_INVENTORY = 16 * 1024**2
_MAX_BYTES = 4 * 1024**3
_RESERVE = 64 * 1024**2


class BundleError(Exception):
    """A desktop release failed validation."""


def _object(path: Path) -> dict[str, object]:
    if path.stat().st_size > 1024**2:
        raise BundleError("oversized bundle metadata")
    doc: object = json.loads(path.read_bytes())
    if not isinstance(doc, dict):
        raise BundleError("expected a metadata object")
    return cast(dict[str, object], doc)


def check_app(out: Path, version: str) -> None:
    package = _object(out / "app" / "package.json")
    if package.get("name") != "quotemem" or package.get("version") != version:
        raise BundleError(f"app/package.json is {package.get('name')} {package.get('version')}, "
                          f"want quotemem {version}")
    if not (out / "app" / "integrations" / "cli" / "quotemem.mjs").is_file():
        raise BundleError("app/integrations/cli/quotemem.mjs is missing")


def check_runs(out: Path, platform: str, version: str, *, work: Path | None = None) -> None:
    """Check both runtimes with a fresh home and no inherited user settings."""
    python, node = RUNTIMES[platform]
    imports = _IMPORTS + (("win32api", "pythoncom") if platform == "windows-x64" else ())
    code = ("import importlib, sys; [importlib.import_module(m) for m in sys.argv[1:]]; "
            "import quotemem; print(quotemem.__version__)")
    commands = (
        [str((out / python).absolute()), "-I", "-B", "-X", "utf8", "-c", code, *imports],
        [str((out / node).absolute()),
         str((out / "app/integrations/cli/quotemem.mjs").absolute()), "--version"],
    )
    with tempfile.TemporaryDirectory(dir=work) as home:
        env = {name: home for name in (
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR",
        )}
        if os.name == "nt":
            windows = os.environ["SystemRoot"]
            env.update(SystemRoot=windows, WINDIR=windows, PATH=str(Path(windows) / "System32"))
        else:
            env["PATH"] = "/usr/bin:/bin"
        env.update(QUOTEMEM_AUTO="0", QUOTEMEM_AUTOSTART="0", QUOTEMEM_AUTO_UPDATE="off")
        for index, command in enumerate(commands):
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(
                command, stdin=subprocess.DEVNULL, capture_output=True, check=False,
                env=env, cwd=home, timeout=180, creationflags=flags,
            )
            said = result.stdout.decode("utf-8", errors="replace").strip()
            correct = said == version if index == 0 else said.split()[-1:] == [version]
            if result.returncode or not correct:
                detail = result.stderr.decode("utf-8", errors="replace")[-6000:]
                raise BundleError(f"{Path(command[0]).name} said {said!r} "
                                  f"(exit {result.returncode}): {detail}")


MH_MAGIC_64 = b"\xcf\xfa\xed\xfe"  # 64-bit, little-endian
FAT_MAGICS = {b"\xca\xfe\xba\xbe": 20, b"\xca\xfe\xba\xbf": 32}  # universal: size of an arch entry
CPU_ARM64 = 0x0100000C
LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB = 0xC, 0x80000018, 0x8000001F
LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB = 0x20, 0x80000023
LC_RPATH, LC_CODE_SIGNATURE = 0x8000001C, 0x1D
LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX = 0x32, 0x24
PLATFORM_MACOS = 1


@dataclass(frozen=True)
class MachO:
    arm64: bool
    minos: tuple[int, int, int] | None
    signed: bool
    dylibs: tuple[tuple[str, bool], ...]  # (name, weak)
    rpaths: tuple[str, ...]


def _cstring(data: bytes, start: int) -> str:
    end = data.find(b"\0", start)
    return data[start:end if end >= 0 else len(data)].decode("utf-8", errors="replace")


def read_macho(path: Path) -> MachO | None:
    """Read arm64 load commands from a thin or universal binary."""
    with path.open("rb") as stream:
        magic = stream.read(4)
        offset = 0
        if magic in FAT_MAGICS or magic[::-1] in FAT_MAGICS:
            order = "big" if magic in FAT_MAGICS else "little"
            count = int.from_bytes(stream.read(4), order)
            if not 0 < count < 32:  # Java class files share the magic
                return None
            size = FAT_MAGICS[magic if order == "big" else magic[::-1]]
            arches = [stream.read(size) for _ in range(count)]
            arm = [a for a in arches if int.from_bytes(a[:4], order) == CPU_ARM64]
            if not arm:
                return MachO(False, None, False, (), ())
            offset = int.from_bytes(arm[0][8:16] if size == 32 else arm[0][8:12], order)
            stream.seek(offset)
            magic = stream.read(4)
            if magic != MH_MAGIC_64:
                raise BundleError(f"{path} has an invalid arm64 slice")
        if magic in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
            return MachO(False, None, False, (), ())
        if magic != MH_MAGIC_64:
            return None
        header = magic + stream.read(28)
        cputype, _, _, ncmds, sizeofcmds = struct.unpack_from("<iIIII", header, 4)
        if sizeofcmds > 16 * 1024**2 or 8 * ncmds > sizeofcmds:
            raise BundleError("invalid Mach-O command table")
        data = stream.read(sizeofcmds)
    minos: tuple[int, int, int] | None = None
    signed = False
    dylibs: list[tuple[str, bool]] = []
    rpaths: list[str] = []
    at = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, at)
        if cmdsize < 8 or at + cmdsize > len(data):
            raise BundleError("invalid Mach-O command size")
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB,
                   LC_LOAD_UPWARD_DYLIB):
            name_at = struct.unpack_from("<I", data, at + 8)[0]
            dylibs.append((_cstring(data[:at + cmdsize], at + name_at), cmd == LC_LOAD_WEAK_DYLIB))
        elif cmd == LC_RPATH:
            path_at = struct.unpack_from("<I", data, at + 8)[0]
            rpaths.append(_cstring(data[:at + cmdsize], at + path_at))
        elif cmd == LC_CODE_SIGNATURE:
            signed = True
        elif cmd == LC_BUILD_VERSION:
            platform, version = struct.unpack_from("<II", data, at + 8)
            if platform == PLATFORM_MACOS:
                minos = (version >> 16, (version >> 8) & 0xFF, version & 0xFF)
        elif cmd == LC_VERSION_MIN_MACOSX:
            version = struct.unpack_from("<I", data, at + 8)[0]
            minos = (version >> 16, (version >> 8) & 0xFF, version & 0xFF)
        at += cmdsize
    return MachO(cputype == CPU_ARM64, minos, signed, tuple(dylibs), tuple(rpaths))


def settings_app(app: Path) -> Path:
    return app.with_name("QuoteMem Settings.app")


def audit_macos(app: Path, version: str | None = None) -> None:
    """Check both apps, including helpers outside the Python and Node tree."""
    for bundle in (app, settings_app(app)):
        contents = bundle / "Contents"
        info = cast(dict[str, object], plistlib.loads((contents / "Info.plist").read_bytes()))
        ident = "io.github.quotemem" + ("" if bundle == app else ".settings")
        if info.get("CFBundleIdentifier") != ident:
            raise BundleError(f"{bundle.name}: wrong identifier")
        if version is not None and any(info.get(key) != version for key in (
            "CFBundleVersion", "CFBundleShortVersionString",
        )):
            raise BundleError(f"{bundle.name}: wrong version")
        priority = info.get("LSArchitecturePriority")
        if not isinstance(priority, list) or priority[:1] != ["arm64"]:
            raise BundleError(f"{bundle.name}: LSArchitecturePriority must start with arm64")
        if info.get("LSRequiresNativeExecution", True) is not True:
            raise BundleError(f"{bundle.name}: conflicting LSRequiresNativeExecution")
        launcher = contents / "MacOS" / bundle.stem
        if info.get("CFBundleExecutable") != launcher.name or not os.access(launcher, os.X_OK):
            raise BundleError(f"{bundle.name}: missing or mismatched launcher")
        images: set[Path] = set()
        for path in bundle.rglob("*"):
            if path.is_symlink():
                if not path.resolve(strict=True).is_relative_to(bundle.resolve()):
                    raise BundleError(f"{path} does not resolve inside the app")
                continue
            if not path.is_file():
                continue
            image = read_macho(path)
            if image is not None:
                if not image.arm64:
                    raise BundleError(f"{path} has no arm64 code")
                images.add(path.resolve())
        if bundle == app:
            for runtime in RUNTIMES["macos-arm64"]:
                if (contents / "Resources" / runtime).resolve() not in images:
                    raise BundleError(f"{runtime} is not an arm64 Mach-O file")


def _check_space(stage: Path, size: int) -> None:
    if size > _MAX_BYTES:
        raise BundleError("oversized desktop release")
    if shutil.disk_usage(stage).free < size + _RESERVE:
        raise OSError(errno.ENOSPC, "not enough room for the desktop release")


def _windows_path(entry: zipfile.ZipInfo) -> str:
    name = entry.orig_filename
    path = name.removesuffix("/")
    if (name != entry.filename or not path.startswith("QuoteMem/") or not name.isascii()
            or not name.isprintable() or any(c in name for c in '<>:"\\|?*')
            or any(not part or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
                   for part in path.split("/"))):
        raise BundleError("invalid Windows archive path")
    mode = stat.S_IFMT(entry.external_attr >> 16)
    if (mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
            or entry.external_attr & 0x408 or entry.flag_bits & 1
            or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            or (entry.is_dir() and entry.file_size)):
        raise BundleError("invalid Windows archive entry")
    return path


def redirected(entry: os.stat_result) -> bool:
    """A link or reparse point must never be traversed in a Windows release."""
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, "st_file_attributes", 0) & 0x400)


def _entry(path: Path) -> os.stat_result:
    info = path.lstat()
    if redirected(info):
        raise PermissionError("linked or redirected Windows path")
    return info


def read_inventory(root: Path) -> tuple[bytes, dict[str, str]]:
    """Read distribution names without using them to construct paths."""
    inventory = root / "files.json"
    _entry(root)
    meta = _entry(inventory)
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > _MAX_INVENTORY:
        raise PermissionError
    raw = inventory.read_bytes()
    data: object = json.loads(raw)
    if not isinstance(data, dict) or not all(
        isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)
        for value in cast(dict[str, object], data).values()
    ):
        raise BundleError("invalid Windows inventory")
    return raw, cast(dict[str, str], data)


def bytecode(relative: Path) -> bool:
    """The bundled interpreter writes its own caches under python."""
    return (relative.parts[0] == "python" and relative.parent.name == "__pycache__"
            and relative.suffix == ".pyc")


def windows_inventory(root: Path) -> str:
    """Verify the staged tree against its complete distribution inventory."""
    raw, files = read_inventory(root)
    inventory = root / "files.json"
    remaining = set(files)
    for folder, directories, names in root.walk(on_error=_unreadable):
        for name in directories:
            path = folder / name
            if not stat.S_ISDIR(_entry(path).st_mode) or path.is_mount():
                raise PermissionError
        for name in names:
            path = folder / name
            entry = _entry(path)
            if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise PermissionError
            if path == inventory:
                continue
            relative = path.relative_to(root).as_posix()
            if relative not in remaining:
                if bytecode(path.relative_to(root)):
                    # The isolated format check may have generated bytecode.
                    path.unlink()
                    continue
                raise PermissionError
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != files[relative]:
                    raise PermissionError
            remaining.remove(relative)
    if remaining:
        raise PermissionError
    return hashlib.sha256(raw).hexdigest()


def _unreadable(error: OSError) -> None:
    raise error


def _windows(archive: Path, stage: Path) -> tuple[Path, str]:
    # The build emits a plain end record. Bound the directory before allocating it.
    with archive.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        if size < 42:
            raise BundleError("truncated Windows archive")
        stream.seek(-42, os.SEEK_END)
        locator = stream.read(20)
        end, disk, start, local, count, length, offset, comment = struct.unpack(
            "<4s4H2IH", stream.read(22)
        )
        if (end != b"PK\x05\x06" or disk or start or comment or local != count
                or locator.startswith(b"PK\x06\x07") or length > 32 * 1024**2
                or offset + length + 22 != size):
            raise BundleError("invalid Windows archive directory")
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if len(entries) != count:
            raise BundleError("inconsistent Windows archive directory")
        members: set[str] = set()
        for entry in entries:
            name = _windows_path(entry).lower()
            if name in members:
                raise BundleError("duplicate Windows archive path")
            members.add(name)
        _check_space(stage, sum(entry.file_size for entry in entries))
        inventory = next((e for e in entries if e.filename == "QuoteMem/files.json"), None)
        if inventory is None or inventory.file_size > _MAX_INVENTORY:
            raise BundleError("missing or oversized Windows inventory")
        seal = hashlib.sha256(source.read(inventory)).hexdigest()
        tree = stage / "QuoteMem"
        tree.mkdir()
        for entry in entries:
            path = stage / entry.filename
            if entry.is_dir():
                path.mkdir()
                continue
            with source.open(entry) as stream, path.open("xb") as target:
                shutil.copyfileobj(stream, target, 1024**2)
                if target.tell() != entry.file_size:
                    raise BundleError("short Windows archive entry")
    if windows_inventory(tree) != seal:
        raise BundleError("changed Windows inventory")
    for name in ("QuoteMem.exe", "QuoteMem Settings.exe", "Uninstall QuoteMem.exe"):
        with (tree / name).open("rb") as program:
            if program.read(2) != b"MZ":
                raise BundleError("invalid Windows launcher")
            program.seek(0x3C)
            program.seek(int.from_bytes(program.read(4), "little"))
            header = program.read(94)
            if header[:4] != b"PE\0\0" or header[92:] != b"\x02\x00":
                raise BundleError("expected a Windows desktop launcher")
    for required in ("README.txt", "launch.pyw", "python/pythonw.exe"):
        if not (tree / required).is_file():
            raise BundleError(f"missing {required}")
    return tree, seal


def detach(stage: Path) -> None:
    """Release the read-only disk image before a retry or a rename."""
    mount = stage / ".image"
    if stage.is_symlink() or mount.is_symlink():
        raise BundleError("linked mount point")
    if mount.is_mount():
        subprocess.run(
            ["/usr/bin/hdiutil", "detach", str(mount)], check=True, timeout=120,
            stdin=subprocess.DEVNULL, capture_output=True,
        )
    if mount.exists():
        mount.rmdir()


def _mac_size(app: Path) -> int:
    if app.is_symlink() or not app.is_dir():
        raise BundleError("missing or linked app")
    total = 0
    for index, path in enumerate(app.rglob("*"), start=1):
        entry = path.lstat()
        if index > _MAX_ENTRIES or not (
            stat.S_ISDIR(entry.st_mode) or stat.S_ISREG(entry.st_mode)
            or (stat.S_ISLNK(entry.st_mode) and not path.readlink().is_absolute()
                and path.resolve(strict=True).is_relative_to(app.resolve()))
        ):
            raise BundleError("invalid disk image entry")
        total += entry.st_size
    return total


def _mac(archive: Path, stage: Path, version: str) -> Path:
    mount = stage / ".image"
    mount.mkdir()
    app = stage / "QuoteMem.app"
    apps = (app, settings_app(app))
    try:
        subprocess.run(
            ["/usr/bin/hdiutil", "attach", str(archive), "-readonly", "-nobrowse",
             "-noautoopen", "-mountpoint", str(mount)], check=True, timeout=300,
            stdin=subprocess.DEVNULL, capture_output=True,
        )
        if not mount.is_mount():
            raise BundleError("disk image not mounted")
        _check_space(stage, sum(_mac_size(mount / bundle.name) for bundle in apps))
        for bundle in apps:
            subprocess.run(
                ["/usr/bin/ditto", str(mount / bundle.name), str(bundle)], check=True,
                timeout=600, stdin=subprocess.DEVNULL, capture_output=True,
            )
    finally:
        detach(stage)
    audit_macos(app, version)
    for bundle in apps:
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", str(bundle)], check=True,
            timeout=300, stdin=subprocess.DEVNULL, capture_output=True,
        )
        signature = subprocess.run(
            ["/usr/bin/codesign", "--display", "--verbose=2", str(bundle)], check=True,
            timeout=60, stdin=subprocess.DEVNULL, capture_output=True,
        )
        if b"Signature=adhoc" not in signature.stderr.splitlines():
            raise BundleError("expected an ad hoc signature")
    tree = app / "Contents/Resources"
    helper = tree / "photo3d/quotemem-photo3d"
    if not os.access(helper, os.X_OK) or read_macho(helper) is None:
        raise BundleError("missing photo helper")
    return tree


def unpack(archive: Path, stage: Path, platform: str, version: str) -> str:
    """Validate a digest-checked desktop release in a new private staging directory."""
    if stage.is_symlink() or stage.is_junction() or any(stage.iterdir()):
        raise BundleError("expected an empty staging directory")
    seal = ""
    try:
        if platform == "macos-arm64":
            tree = _mac(archive, stage, version)
        elif platform == "windows-x64":
            tree, seal = _windows(archive, stage)
        else:
            raise BundleError("unsupported desktop platform")
    except (zipfile.BadZipFile, zlib.error, struct.error, EOFError, RuntimeError) as exc:
        raise BundleError("invalid desktop archive") from exc
    record = _object(tree / "bundle.json")
    dists = record.get("distributions")
    if (record.get("format") != 1 or record.get("name") != "quotemem"
            or record.get("version") != version or record.get("platform") != platform
            or not isinstance(dists, dict)
            or cast(dict[str, object], dists).get("quotemem") != version):
        raise BundleError("unexpected desktop release")
    check_app(tree, version)
    check_runs(tree, platform, version, work=stage)
    return seal
