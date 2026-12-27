"""Assemble the desktop bundle: QuoteMem with its own Python and Node, nothing to install first.

The bundle holds the release's own wheel and npm tarball, unchanged, next to two upstream
runtimes that run from any folder: a python-build-standalone CPython with the wheel's
hash-locked dependencies installed into it, and the official Node. On Windows the tree is the
unzipped folder (packaging/windows) and the release zip holds it as it is; on macOS it is
QuoteMem.app/Contents/Resources, and the build adds the app's Info.plist, launcher and icon
(packaging/macos), and next to the app QuoteMem Settings.app, which opens the setup page again.

    <out>/
      python/        CPython; Lib/site-packages holds the locked dependencies and the wheel
      node/node.exe  Node.js (node/bin/node on macOS)
      app/           the npm tarball unpacked (its package/ folder)
      photo3d/       macOS only: quotemem-photo3d, which makes a 3D model of a place from
                     photos (packaging/macos/photo3d, compiled with swiftc at build time)
      QuoteMem.exe   what the user double-clicks: runs launch.pyw with no console window
      QuoteMem Settings.exe   the same, opening the setup page
      Uninstall QuoteMem.exe  the same, asking first, then running --remove
      launch.pyw     starts the service, the setup page or the console (packaging/windows)
      README.txt     English instructions and a link to the Chinese guide
      bundle.json    the version, the SHA-256 of each input, every installed distribution
      LICENSES/      the licence files of Python, Node and every installed distribution

Commands (Python 3.12 or later, standard library only; run with -I):

    build_bundle.py fetch --platform windows-x64|macos-arm64 --to <dir> [--name python ...]
        Download the pinned inputs of packaging/inputs.txt, each checked against its SHA-256.
    build_bundle.py build --platform windows-x64|macos-arm64 --dist <dist> --out <tree|app>
        [--inputs <dir>] [--sums-sha256 <hex>] [--uv <uv>] [--no-check] [--cross]
        <dist> holds the release files and their SHA256SUMS (the release workflow's build
        artifact). Every line of SHA256SUMS is checked first; --sums-sha256 also checks that
        file's own digest. The inputs are fetched into <dir> when missing (default
        <tree>-inputs). The tree is installed with uv from packaging/locks/<platform>.txt
        (--require-hashes, wheels but for SOURCE_ONLY), trimmed (no pip, tkinter, idlelib, test
        suites, console-script launchers or .pyc: Python writes those on first use), checked
        for paths too long for Windows or, on macOS, for Mach-O files without arm64 code or with
        a library missing, and, on the platform it is built for, started once. On Windows the two
        launchers are compiled there (.NET Framework 4's csc.exe). --cross installs on another
        platform what uv picks for the bundle's (to check a macOS tree on Linux); such a tree is
        not run. On macOS the photo3d helper is compiled into the tree with the platform's macOS
        target (swiftc of Xcode or its command line tools) and asked once for its capability.
    build_bundle.py audit-macos <QuoteMem.app>
        Check the launch preferences and native code in both apps on disk.
    build_bundle.py zip --tree <tree> --out <dir>
        Pack a built Windows tree as <dir>/QuoteMem-<version>-windows-x64.zip, everything inside
        one QuoteMem folder.

The build stops with a message and exit code 1 on any failed check.
"""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

HERE = Path(__file__).resolve().parent
OUTPUT_TAIL = 6000
INPUTS = HERE / "inputs.txt"
LOCKS = HERE / "locks"
LAUNCHER = HERE / "windows" / "launch.pyw"
README = HERE / "windows" / "README.txt"
# The programs at the top of the Windows folder, built from one C# file: name, title, defines.
LAUNCHER_SOURCE = HERE / "windows" / "QuoteMem.cs"
EXES = (("QuoteMem.exe", "QuoteMem", ()),
        ("QuoteMem Settings.exe", "QuoteMem Settings", ("SETTINGS",)),
        ("Uninstall QuoteMem.exe", "Uninstall QuoteMem", ("UNINSTALL",)))
# Their icon: the tray's own, from the installed wheel.
EXE_ICON = "python/Lib/site-packages/quotemem/agent/tray/icons/tray-running.ico"
# The folder every file of the Windows zip is in.
ZIP_FOLDER = "QuoteMem"
MACOS = HERE / "macos"
# Made next to QuoteMem.app; it opens the setup page again (packaging/macos/Settings.sh).
SETTINGS_APP = "QuoteMem Settings.app"
# The helper that makes a 3D model of a place from photos (RealityKit Object Capture), one Swift
# file compiled into the macOS tree, beside python/ (the interpreter's parents[2]).
PHOTO3D_SOURCE = MACOS / "photo3d" / "main.swift"
PHOTO3D = "photo3d/quotemem-photo3d"
# The app icon (QuoteMem.app), from the project logo.
ICON = HERE.parent / "docs" / "images" / "icon.png"

# A path inside the QuoteMem folder may have at most this many characters, so that the folder
# itself (for example C:\Users\<name>\Downloads\QuoteMem-<version>-windows-x64\QuoteMem)
# fits in Windows' 260 limit.
PATH_LIMIT = 200
# Parts of the standard library and of the runtime folder that QuoteMem never uses (the
# runtime parts: Windows; each platform lists its own).
TRIM_LIB = ("tkinter", "idlelib", "turtledemo", "test", "ensurepip", "lib2to3")
TRIM_RUNTIME = ("tcl", "Scripts", "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll")
# Folders of bundled test suites inside installed distributions.
TRIM_PACKAGE_DIRS = ("tests", "test")
# Dependencies that publish no wheel: built from source at bundle time. Keep in step with
# SOURCE_ONLY in packaging/locks/compile.sh, which writes BUILD_CONSTRAINTS for them.
SOURCE_ONLY = ("antlr4-python3-runtime",)
BUILD_CONSTRAINTS = "build-constraints.txt"
LICENSE_PREFIXES =("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")
LICENSE_FALLBACKS = HERE / "licenses"


class BundleError(Exception):
    """A failed check; the message says what and where."""


@dataclass(frozen=True)
class Platform:
    name: str
    host: str  # the sys.platform that can run this platform's interpreter
    triple: str  # uv's --python-platform, for a build on another platform (--cross)
    root: str  # where the tree goes inside --out ("" for the folder itself)
    python: str  # the interpreter, relative to the tree
    site_packages: str
    lib: str
    node: str  # the node program in the tree; below node/ it has the same path in the archive
    python_licenses: str  # the folder of the runtime's own licence file, relative to the tree
    trim_runtime: tuple[str, ...]  # glob patterns, relative to the tree's python/ folder
    keep_bin: str | None  # in python/bin, only names matching this are kept (None: no bin)
    import_check: tuple[str, ...]
    path_limit: int | None  # see PATH_LIMIT; None where paths are not limited
    # The macOS release every wheel is picked for (uv's MACOSX_DEPLOYMENT_TARGET), on every
    # build machine; None where wheel tags carry no OS release. The app asks for no newer one.
    macos_target: str | None = None


IMPORT_COMMON = ("quotemem", "numpy", "cryptography", "sqlalchemy", "pandas", "uvicorn")

PLATFORMS = {
    "windows-x64": Platform(
        name="windows-x64",
        host="win32",
        triple="x86_64-pc-windows-msvc",
        root="",
        python="python/python.exe",
        site_packages="python/Lib/site-packages",
        lib="python/Lib",
        node="node/node.exe",
        python_licenses="python",
        trim_runtime=TRIM_RUNTIME,
        keep_bin=None,
        import_check=(*IMPORT_COMMON, "win32api", "pythoncom"),
        path_limit=PATH_LIMIT,
    ),
    # QuoteMem.app: the tree is the app's Contents/Resources (packaging/macos).
    "macos-arm64": Platform(
        name="macos-arm64",
        host="darwin",
        triple="aarch64-apple-darwin",
        root="Contents/Resources",
        python="python/bin/python3",
        site_packages="python/lib/python3.12/site-packages",
        lib="python/lib/python3.12",
        node="node/bin/node",
        python_licenses="python/lib/python3.12",
        # Tcl/Tk, the C headers and man pages, and libpython (python3.12 is linked statically;
        # nothing in the tree loads the library: macho_problems checks every reference).
        trim_runtime=("include", "share", "lib/pkgconfig", "lib/itcl*", "lib/thread*",
                      "lib/tcl*", "lib/tk*", "lib/libtcl*", "lib/libtk*", "lib/libpython*",
                      "lib/python3.12/lib-dynload/_tkinter.*"),
        keep_bin=r"python(3(\.\d+)?)?",
        import_check=IMPORT_COMMON,
        path_limit=None,
        # Node 24 asks for 13.5 itself; every locked wheel has an arm64 file for an older macOS.
        macos_target="13.5",
    ),
}


@dataclass(frozen=True)
class Input:
    name: str
    platform: str
    version: str
    sha256: str
    file: str
    urls: tuple[str, ...]


class Runner(Protocol):
    """Runs a program and raises BundleError if it fails; ``env`` adds to the environment."""

    def __call__(self, args: Sequence[str], env: Mapping[str, str] | None = None) -> None: ...


def _say(message: str) -> None:
    print(f"build_bundle: {message}", flush=True)


def platform_of(name: str) -> Platform:
    if name not in PLATFORMS:
        raise BundleError(f"unknown platform {name!r}; this script builds {sorted(PLATFORMS)}")
    return PLATFORMS[name]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --- inputs ---------------------------------------------------------------------------------

def parse_inputs(text: str) -> list[Input]:
    """The entries of inputs.txt; a malformed line is an error."""
    entries: list[Input] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 6:
            raise BundleError(f"inputs.txt:{number}: want name platform version sha256 file url...")
        name, platform, version, sha, file, *urls = fields
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise BundleError(f"inputs.txt:{number}: {sha!r} is not a lowercase SHA-256")
        if "/" in file or "\\" in file:
            raise BundleError(f"inputs.txt:{number}: the file name {file!r} has a folder in it")
        entries.append(Input(name, platform, version, sha, file, tuple(urls)))
    return entries


def input_for(entries: Sequence[Input], name: str, platform: str) -> Input:
    for entry in entries:
        if entry.name == name and entry.platform == platform:
            return entry
    raise BundleError(f"inputs.txt has no {name} for {platform}")


def fetch(entry: Input, folder: Path, attempts: int = 2) -> Path:
    """The input's file in ``folder``, downloaded when missing; its SHA-256 is always checked."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / entry.file
    if target.is_file():
        if sha256_of(target) == entry.sha256:
            return target
        _say(f"{target} has another SHA-256; downloading it again")
        target.unlink()
    part = folder / (entry.file + ".part")
    for url in entry.urls:
        for attempt in range(1, attempts + 1):
            part.unlink(missing_ok=True)
            request = urllib.request.Request(url, headers={"User-Agent": "quotemem-bundle"})
            try:
                with (urllib.request.urlopen(request, timeout=60) as response,
                      part.open("wb") as out):
                    shutil.copyfileobj(response, out, 1 << 20)
            except (OSError, urllib.error.URLError) as exc:
                _say(f"{entry.name}: {url} failed ({exc}), attempt {attempt}")
                continue
            got = sha256_of(part)
            if got == entry.sha256:
                part.replace(target)
                _say(f"{entry.name} {entry.version}: {target.name} ({target.stat().st_size} bytes)")
                return target
            _say(f"{entry.name}: {url} gave SHA-256 {got}, want {entry.sha256}")
            break
    part.unlink(missing_ok=True)
    raise BundleError(f"could not download {entry.file} with SHA-256 {entry.sha256}")


# --- release files --------------------------------------------------------------------------

def check_dist(dist: Path, sums_sha256: str | None) -> tuple[Path, Path, str]:
    """The wheel, the npm tarball and their version, after SHA256SUMS is checked line by line."""
    sums = dist / "SHA256SUMS"
    if not sums.is_file():
        raise BundleError(f"{sums} is missing")
    if sums_sha256 is not None and sha256_of(sums) != sums_sha256.lower():
        raise BundleError(f"{sums} has SHA-256 {sha256_of(sums)}, want {sums_sha256}")
    listed: dict[str, str] = {}
    for number, line in enumerate(sums.read_text("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](\S+)", line.strip())
        if match is None:
            raise BundleError(f"SHA256SUMS:{number}: not '<sha256>  <file>'")
        digest, name = match.groups()
        file = dist / name
        if "/" in name or "\\" in name or not file.is_file():
            raise BundleError(f"SHA256SUMS lists {name}, which is not a file in {dist}")
        if sha256_of(file) != digest:
            raise BundleError(f"{name} does not match SHA256SUMS")
        listed[name] = digest
    wheels = [n for n in listed if re.fullmatch(r"quotemem-[^-]+-py3-none-any\.whl", n)]
    tarballs = [n for n in listed if re.fullmatch(r"quotemem-[^-]+\.tgz", n)]
    if len(wheels) != 1 or len(tarballs) != 1:
        raise BundleError("SHA256SUMS must list one quotemem wheel and one .tgz, "
                          f"not {sorted(listed)}")
    version = wheels[0].split("-")[1]
    if tarballs[0] != f"quotemem-{version}.tgz":
        raise BundleError(f"the wheel is {version} but the npm tarball is {tarballs[0]}")
    return dist / wheels[0], dist / tarballs[0], version


# --- extraction -----------------------------------------------------------------------------

def extract_python(archive: Path, out: Path) -> None:
    """python-build-standalone's archive holds one python/ folder: it becomes <out>/python."""
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        stray = [m.name for m in members if m.name != "python" and not m.name.startswith("python/")]
        if stray:
            raise BundleError(f"{archive.name} has entries outside python/: {stray[:3]}")
        try:
            tar.extractall(out, members=members, filter="data")
        except tarfile.TarError as exc:
            raise BundleError(f"{archive.name}: {exc}") from exc


def extract_node(archive: Path, platform: Platform, out: Path) -> Path:
    """The node program and Node's LICENSE from the official archive (the Windows .zip or the
    macOS .tar.gz); the rest (npm, corepack, headers) is not used."""
    top = archive.name.removesuffix(".zip").removesuffix(".tar.gz")
    program = Path(platform.node).relative_to("node").as_posix()
    wanted = {f"{top}/{program}": out / platform.node, f"{top}/LICENSE": out / "node" / "LICENSE"}
    for target in wanted.values():
        target.parent.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            for member, target in wanted.items():
                if member not in names:
                    raise BundleError(f"{archive.name} has no {member}")
                with zf.open(member) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    else:
        with tarfile.open(archive, "r:gz") as tar:
            for member, target in wanted.items():
                try:
                    info = tar.getmember(member)
                except KeyError:
                    raise BundleError(f"{archive.name} has no {member}") from None
                src = tar.extractfile(info) if info.isfile() else None
                if src is None:
                    raise BundleError(f"{archive.name}: {member} is not a regular file")
                with src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
        (out / platform.node).chmod(0o755)
    return out / "node" / "LICENSE"


def extract_package(tarball: Path, out: Path) -> None:
    """The npm tarball's package/ folder becomes <out>/app, byte for byte."""
    with tarfile.open(tarball, "r:gz") as tar:
        members: list[tarfile.TarInfo] = []
        for member in tar.getmembers():
            if member.name in ("package", "package/"):
                continue
            if not member.name.startswith("package/"):
                raise BundleError(f"{tarball.name} has an entry outside package/: {member.name}")
            member.name = "app/" + member.name.removeprefix("package/")
            members.append(member)
        try:
            tar.extractall(out, members=members, filter="data")
        except tarfile.TarError as exc:
            raise BundleError(f"{tarball.name}: {exc}") from exc


# --- install and trim -----------------------------------------------------------------------

def run_checked(args: Sequence[str], env: Mapping[str, str] | None = None) -> None:
    _say("$ " + " ".join([*(f"{k}={v}" for k, v in (env or {}).items()), *args]))
    result = subprocess.run(list(args), check=False,
                            env=None if env is None else {**os.environ, **env})
    if result.returncode != 0:
        raise BundleError(f"{Path(args[0]).name} {args[1] if len(args) > 1 else ''} "
                          f"exited {result.returncode}")


def install(uv: str, python: Path, lock: Path, wheel: Path, run: Runner, *,
            platform: Platform, cross: bool = False, site: Path | None = None,
            python_version: str = "3.12") -> None:
    """The locked dependencies (hash-checked; wheels, except SOURCE_ONLY, built with the
    hash-pinned tools of build-constraints.txt), then the release wheel alone.

    With ``cross`` (a build on another platform, to check the tree there) the files go into
    ``site`` as uv picks them for that platform and ``python_version`` (major.minor), and the
    bundled interpreter is not run. Where the platform has a ``macos_target``, uv picks the
    wheels for that platform and macOS release on any build machine, not for the machine's own
    macOS."""
    if not cross:
        target = ["--python", str(python), "--break-system-packages"]
    else:
        assert site is not None
        target = ["--target", str(site), "--python-version", python_version]
    if cross or platform.macos_target is not None:
        target += ["--python-platform", platform.triple]
    env = (None if platform.macos_target is None
           else {"MACOSX_DEPLOYMENT_TARGET": platform.macos_target})
    common = [uv, "pip", "install", "--no-config", *target, "--link-mode", "copy", "--no-progress"]
    source_only = [arg for name in SOURCE_ONLY for arg in ("--no-binary", name)]
    run([*common, "--require-hashes", "--only-binary", ":all:", *source_only,
         "--build-constraints", str(lock.with_name(BUILD_CONSTRAINTS)), "-r", str(lock)], env)
    run([*common, "--no-deps", "--no-index", str(wheel)], env)
    if not cross:
        run([uv, "pip", "check", "--no-config", "--python", str(python)])


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def trim(out: Path, platform: Platform) -> None:
    lib = out / platform.lib
    site = out / platform.site_packages
    for name in TRIM_LIB:
        _remove(lib / name)
    runtime = out / "python"
    for pattern in platform.trim_runtime:
        for path in sorted(runtime.glob(pattern)):
            _remove(path)
    if platform.keep_bin is not None:
        # Only the interpreter: the other programs there (pip, idle, the console scripts of
        # the installed distributions) name the build machine's path in their first line.
        for path in sorted((runtime / "bin").iterdir()):
            if not re.fullmatch(platform.keep_bin, path.name):
                _remove(path)
    _remove(site / "bin")  # console scripts of a --cross install
    for path in list(site.iterdir()):
        if path.name == "pip" or re.fullmatch(r"pip-[^-]+\.dist-info", path.name):
            _remove(path)
    for path in sorted(site.rglob("*"), key=lambda p: len(p.parts)):
        if path.is_dir() and path.name in TRIM_PACKAGE_DIRS and path.exists():
            _remove(path)
    for path in sorted(out.rglob("__pycache__"), key=lambda p: len(p.parts)):
        if path.exists():
            _remove(path)
    for path in out.rglob("*.pyc"):
        path.unlink()


# --- licences and record --------------------------------------------------------------------

@dataclass(frozen=True)
class Distribution:
    name: str
    version: str
    licenses: tuple[str, ...]  # relative to LICENSES/


def _metadata(dist_info: Path) -> tuple[str, str]:
    headers = email.parser.Parser().parsestr(
        (dist_info / "METADATA").read_text("utf-8", errors="replace"), headersonly=True)
    name, version = headers.get("Name"), headers.get("Version")
    if not name or not version:
        raise BundleError(f"{dist_info} has no Name or Version in METADATA")
    return str(name), str(version)


def _license_files(dist_info: Path) -> list[Path]:
    found = [p for p in (dist_info / "licenses").rglob("*") if p.is_file()]
    found += [p for p in dist_info.iterdir()
              if p.is_file() and p.name.upper().startswith(LICENSE_PREFIXES)]
    return sorted(set(found))


def collect_licenses(out: Path, platform: Platform, node_license: Path) -> list[Distribution]:
    """Copy every licence file into LICENSES/ and return the installed distributions."""
    licenses = out / "LICENSES"
    licenses.mkdir()
    runtime = out / platform.python_licenses
    python_files = sorted(p for p in runtime.iterdir()
                          if p.is_file() and p.name.upper().startswith(LICENSE_PREFIXES))
    if not python_files:
        raise BundleError(f"no licence file in {runtime}")
    for source in python_files:
        shutil.copy2(source, licenses / f"python-{source.name}")
    shutil.copy2(node_license, licenses / "node-LICENSE")
    dists: list[Distribution] = []
    site = out / platform.site_packages
    for dist_info in sorted(site.glob("*.dist-info")):
        name, version = _metadata(dist_info)
        folder = Path("python-packages") / f"{name}-{version}"
        copied: list[str] = []
        for source in _license_files(dist_info):
            rel = folder / source.relative_to(dist_info)
            (licenses / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, licenses / rel)
            copied.append(rel.as_posix())
        fallback = LICENSE_FALLBACKS / f"{name.lower()}-{version}.txt"
        if not copied and fallback.is_file():
            rel = folder / "LICENSE.txt"
            (licenses / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fallback, licenses / rel)
            copied.append(rel.as_posix())
        dists.append(Distribution(name, version, tuple(copied)))
    lines = ["Licences of the software in this QuoteMem bundle.", "",
             "Python (python-build-standalone CPython): "
             + ", ".join(f"python-{p.name}" for p in python_files),
             "Node.js: node-LICENSE", "", f"Python distributions in {platform.site_packages}:"]
    for dist in dists:
        where = ", ".join(dist.licenses) if dist.licenses else "no licence file in its dist-info"
        lines.append(f"  {dist.name} {dist.version}: {where}")
    (licenses / "README.txt").write_text("\n".join(lines) + "\n", "utf-8", newline="\n")
    return dists


def write_record(out: Path, *, platform: Platform, version: str, wheel: Path, tarball: Path,
                 python: Input, node: Input, lock: Path,
                 dists: Sequence[Distribution]) -> dict[str, object]:
    record: dict[str, object] = {
        "format": 1,
        "name": "quotemem",
        "version": version,
        "platform": platform.name,
        "wheel": {"file": wheel.name, "sha256": sha256_of(wheel)},
        "npm": {"file": tarball.name, "sha256": sha256_of(tarball)},
        "python": {"version": python.version, "file": python.file, "sha256": python.sha256},
        "node": {"version": node.version, "file": node.file, "sha256": node.sha256},
        "lock": {"file": f"packaging/locks/{lock.name}", "sha256": sha256_of(lock)},
        "build_constraints": {"file": f"packaging/locks/{BUILD_CONSTRAINTS}",
                              "sha256": sha256_of(lock.with_name(BUILD_CONSTRAINTS))},
        "distributions": {d.name: d.version for d in sorted(dists, key=lambda d: d.name.lower())},
        "licenses_missing": sorted(d.name for d in dists if not d.licenses),
    }
    text = json.dumps(record, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    (out / "bundle.json").write_text(text, "utf-8", newline="\n")
    return record


# --- checks ---------------------------------------------------------------------------------

def long_paths(out: Path, platform: Platform, cache_tag: str,
               limit: int = PATH_LIMIT) -> list[str]:
    """Paths inside the tree longer than ``limit``, counted as Windows writes them, including the
    .pyc files Python writes next to each module of python/Lib on first use."""
    lib = (out / platform.lib).resolve()
    found: list[str] = []
    for path in out.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(out).as_posix()
        candidates = [rel]
        if path.suffix == ".py" and path.resolve().is_relative_to(lib):
            parent = path.parent.relative_to(out).as_posix()
            candidates.append(f"{parent}/__pycache__/{path.stem}.{cache_tag}.pyc")
        for candidate in candidates:
            if len(candidate) > limit:
                found.append(f"{len(candidate)} {candidate.replace('/', chr(92))}")
    return sorted(found, key=lambda line: (-int(line.split()[0]), line))


def check_app(out: Path, version: str) -> None:
    package = json.loads((out / "app" / "package.json").read_text("utf-8"))
    if package.get("name") != "quotemem" or package.get("version") != version:
        raise BundleError(f"app/package.json is {package.get('name')} {package.get('version')}, "
                          f"want quotemem {version}")
    if not (out / "app" / "integrations" / "cli" / "quotemem.mjs").is_file():
        raise BundleError("app/integrations/cli/quotemem.mjs is missing")


def check_runs(out: Path, platform: Platform, version: str) -> None:
    """Start the bundled Python and Node once (no .pyc written, no network)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "QUOTEMEM_"))}
    code = ("import importlib, sys; [importlib.import_module(m) for m in sys.argv[1:]]; "
            "import quotemem; print(quotemem.__version__)")
    python = subprocess.run([str(out / platform.python), "-I", "-B", "-X", "utf8", "-c", code,
                             *platform.import_check], capture_output=True, env=env, check=False)
    said = python.stdout.decode("utf-8", errors="replace").strip()
    if python.returncode != 0 or said != version:
        raise BundleError(f"the bundled Python said {said!r} (exit {python.returncode}): "
                          + python.stderr.decode("utf-8", errors="replace")[-OUTPUT_TAIL:])
    node = subprocess.run([str(out / platform.node),
                           str(out / "app" / "integrations" / "cli" / "quotemem.mjs"),
                           "--version"], capture_output=True, env=env, check=False)
    said = node.stdout.decode("utf-8", errors="replace").strip()
    if node.returncode != 0 or said.split()[-1:] != [version]:
        raise BundleError(f"the bundled Node CLI said {said!r} (exit {node.returncode}): "
                          + node.stderr.decode("utf-8", errors="replace")[-OUTPUT_TAIL:])
    _say(f"the bundled Python and Node both report {version}")


# --- the Windows launchers, the README and the zip ------------------------------------------

def write_readme(out: Path) -> None:
    """README.txt as Notepad reads it everywhere: UTF-8 with a BOM, CRLF line ends."""
    text = README.read_text("utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
    (out / README.name).write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))


def file_version(version: str) -> str:
    """The four-number file version Windows shows for a release version; missing numbers are 0."""
    match = re.match(r"\d+(?:\.\d+){0,3}", version)
    numbers = (match.group(0) if match else "0").split(".")
    return ".".join((numbers + ["0", "0", "0"])[:4])


def assembly_info(title: str, version: str) -> str:
    number = file_version(version)
    attributes = [("AssemblyTitle", title), ("AssemblyProduct", "QuoteMem"),
                  ("AssemblyDescription", title), ("AssemblyVersion", number),
                  ("AssemblyFileVersion", number), ("AssemblyInformationalVersion", version)]
    return "".join(f'[assembly: System.Reflection.{name}("{value}")]\n'
                   for name, value in attributes)


def csc_path(env: dict[str, str] | None = None) -> Path:
    """The C# compiler of .NET Framework 4, part of every Windows 10 and 11."""
    windir = (env if env is not None else dict(os.environ)).get("WINDIR", r"C:\Windows")
    return Path(windir) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


def launcher_commands(csc: Path, out: Path, work: Path) -> list[list[str]]:
    """One csc command per program of EXES; ``work`` holds each one's assembly-info file."""
    commands: list[list[str]] = []
    for name, _, defines in EXES:
        info = work / f"{Path(name).stem.replace(' ', '-')}-info.cs"
        commands.append([
            str(csc), "/nologo", "/noconfig", "/target:winexe", "/platform:anycpu", "/optimize+",
            "/codepage:65001", "/r:System.dll", f"/win32icon:{out / EXE_ICON}",
            f"/out:{out / name}", *(f"/define:{d}" for d in defines),
            str(LAUNCHER_SOURCE), str(info)])
    return commands


def build_launchers(out: Path, version: str, work: Path, run: Runner,
                    csc: Path | None = None) -> None:
    """Compile the programs of EXES into the tree (Windows only)."""
    csc = csc or csc_path()
    if not csc.is_file():
        raise BundleError(f"{csc} is missing: .NET Framework 4 compiles the launchers")
    if not (out / EXE_ICON).is_file():
        raise BundleError(f"the icon {EXE_ICON} is not in the tree")
    work.mkdir(parents=True, exist_ok=True)
    for (_, title, _), command in zip(EXES, launcher_commands(csc, out, work), strict=True):
        Path(command[-1]).write_text(assembly_info(title, version), "utf-8")
        run(command)
    for name, _, _ in EXES:
        if not (out / name).is_file():
            raise BundleError(f"csc made no {name}")
    shutil.rmtree(work, ignore_errors=True)


def zip_name(record: dict[str, object]) -> str:
    return f"QuoteMem-{record['version']}-{record['platform']}.zip"


def zip_tree(tree: Path, dest: Path, when: tuple[int, int, int, int, int, int]) -> Path:
    """Pack the built tree as dest/QuoteMem-<version>-<platform>.zip, every entry inside one
    QuoteMem folder, in a fixed order, all with the time ``when``."""
    record = json.loads((tree / "bundle.json").read_text("utf-8"))
    missing = [n for n in (*(name for name, _, _ in EXES), README.name, LAUNCHER.name)
               if not (tree / n).is_file()]
    if missing:
        raise BundleError(f"{tree} has no {', '.join(missing)}: build it on Windows first")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / zip_name(record)
    if target.exists():
        raise BundleError(f"{target} exists already")
    part = target.with_name(target.name + ".part")
    paths = sorted(tree.rglob("*"), key=lambda p: p.relative_to(tree).as_posix())
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in paths:
            rel = path.relative_to(tree).as_posix()
            info = zipfile.ZipInfo(f"{ZIP_FOLDER}/{rel}" + ("/" if path.is_dir() else ""), when)
            info.create_system = 0  # Windows file attributes, as Windows' own zip writes them
            info.external_attr = 0x10 if path.is_dir() else 0x20
            info.compress_type = zipfile.ZIP_STORED if path.is_dir() else zipfile.ZIP_DEFLATED
            zf.writestr(info, b"" if path.is_dir() else path.read_bytes(), compresslevel=9)
    part.replace(target)
    return target


def zip_time(env: dict[str, str] | None = None) -> tuple[int, int, int, int, int, int]:
    """SOURCE_DATE_EPOCH's time (UTC), else now; never before 1980, zip's first year."""
    stamp = (env if env is not None else dict(os.environ)).get("SOURCE_DATE_EPOCH")
    moment = time.gmtime(int(stamp)) if stamp and stamp.isdigit() else time.localtime()
    return max((moment[0], moment[1], moment[2], moment[3], moment[4], moment[5]),
               (1980, 1, 1, 0, 0, 0))
# --- macOS: Mach-O check and the app bundle -------------------------------------------------

MH_MAGIC_64 = b"\xcf\xfa\xed\xfe"  # a 64-bit Mach-O file, little-endian
FAT_MAGICS = {b"\xca\xfe\xba\xbe": 20, b"\xca\xfe\xba\xbf": 32}  # universal: size of an arch entry
CPU_ARM64 = 0x0100000C
LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB = 0xC, 0x80000018, 0x8000001F
LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB = 0x20, 0x80000023
LC_RPATH, LC_CODE_SIGNATURE = 0x8000001C, 0x1D
LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX = 0x32, 0x24
PLATFORM_MACOS = 1
# The oldest macOS the app claims, whatever its files ask for (python-build-standalone's floor).
MACOS_FLOOR = (11, 0, 0)
SYSTEM_PREFIXES = ("/usr/lib/", "/System/")
# Suffixes of Windows programs and libraries (a wheel for the wrong platform would carry them).
WINDOWS_CODE = (".exe", ".dll", ".pyd")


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
    """The arm64 image of a Mach-O file (thin or universal), or None for any other file. A file
    with no arm64 image is returned with arm64=False."""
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
        data = stream.read(sizeofcmds)
    minos: tuple[int, int, int] | None = None
    signed = False
    dylibs: list[tuple[str, bool]] = []
    rpaths: list[str] = []
    at = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, at)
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


def _resolve(name: str, image: Path, rpaths: Sequence[str], executable_dir: Path) -> bool:
    def expand(text: str) -> Path:
        text = text.replace("@loader_path", str(image.parent))
        return Path(text.replace("@executable_path", str(executable_dir)))
    if name.startswith(SYSTEM_PREFIXES):
        return True
    if name.startswith("@rpath/"):
        rest = name.removeprefix("@rpath/")
        return any((expand(rpath) / rest).exists() for rpath in rpaths)
    if name.startswith(("@loader_path/", "@executable_path/")):
        return expand(name).exists()
    return False


@dataclass(frozen=True)
class MachOReport:
    files: int
    minimum: tuple[int, int, int]  # the newest macOS any file asks for (at least MACOS_FLOOR)
    unsigned: tuple[str, ...]  # relative to the tree; build_dmg.sh signs them ad hoc
    problems: tuple[str, ...]


def check_macho(tree: Path, platform: Platform) -> MachOReport:
    """Every Mach-O file in the tree has an arm64 image, and every library it loads is either the
    system's or a file in the tree; no Linux or Windows program is there, and none asks for a
    newer macOS than the platform's target."""
    executable_dir = (tree / platform.python).parent
    minimum = MACOS_FLOOR
    target = (None if platform.macos_target is None
              else tuple(int(part) for part in (platform.macos_target + ".0.0").split(".")[:3]))
    count = 0
    unsigned: list[str] = []
    problems: list[str] = []
    for path in sorted(tree.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        image = read_macho(path)
        rel = path.relative_to(tree).as_posix()
        if image is None:
            with path.open("rb") as stream:
                head = stream.read(4)
            if head == b"\x7fELF" or (head[:2] == b"MZ" and path.suffix.lower() in WINDOWS_CODE):
                problems.append(f"{rel} is a Linux or Windows program, not a macOS one")
            continue
        count += 1
        if not image.arm64:
            problems.append(f"{rel} has no arm64 code")
            continue
        if image.minos is not None:
            minimum = max(minimum, image.minos)
            if target is not None and image.minos > target:
                problems.append(f"{rel} asks for macOS {'.'.join(map(str, image.minos))}, "
                                f"newer than the target {platform.macos_target}")
        if not image.signed:
            unsigned.append(rel)
        for name, weak in image.dylibs:
            if not weak and not _resolve(name, path, image.rpaths, executable_dir):
                problems.append(f"{rel} loads {name}, which is not in the app or the system")
    return MachOReport(count, minimum, tuple(unsigned), tuple(problems))


# A wheel platform tag that runs on macOS on Apple silicon.
MACOS_WHEEL_PLATFORM = re.compile(r"any|macosx_\d+_\d+_(?:arm64|universal2)")


def foreign_wheels(site: Path) -> list[str]:
    """The installed distributions whose wheel tags name no platform macOS arm64 can run."""
    found: list[str] = []
    for wheel in sorted(site.glob("*.dist-info/WHEEL")):
        tags = [line.split(":", 1)[1].strip() for line in wheel.read_text("utf-8").splitlines()
                if line.startswith("Tag:")]
        if not any(all(MACOS_WHEEL_PLATFORM.fullmatch(part)
                       for part in tag.rsplit("-", 1)[-1].split("."))
                   for tag in tags):
            found.append(f"{wheel.parent.name} is tagged {', '.join(tags) or 'nothing'}")
    return found


def photo3d_command(swiftc: str, tree: Path, platform: Platform) -> list[str]:
    """The swiftc command that compiles the photo3d helper into ``tree`` for the platform's
    macOS target (system frameworks only: RealityKit, ModelIO, ImageIO, CoreGraphics)."""
    if platform.macos_target is None:
        raise BundleError(f"{platform.name} has no macOS target for the photo3d helper")
    return [swiftc, "-O", "-parse-as-library",
            "-target", f"arm64-apple-macos{platform.macos_target}",
            "-o", str(tree / PHOTO3D), str(PHOTO3D_SOURCE)]


def build_photo3d(tree: Path, platform: Platform, run: Runner, swiftc: str) -> None:
    """Compile the photo3d helper into the tree; it must come out as an arm64 program."""
    command = photo3d_command(swiftc, tree, platform)
    (tree / PHOTO3D).parent.mkdir(parents=True, exist_ok=True)
    run(command)
    helper = tree / PHOTO3D
    image = read_macho(helper) if helper.is_file() else None
    if image is None or not image.arm64:
        raise BundleError(f"swiftc made no arm64 program at {PHOTO3D}")
    helper.chmod(0o755)


def check_photo3d(tree: Path) -> None:
    """Ask the compiled helper once what this Mac supports (one JSON line, exit 0)."""
    try:
        result = subprocess.run([str(tree / PHOTO3D), "--check"], capture_output=True,
                                check=False, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise BundleError("the photo3d helper did not answer --check in 60 s") from exc
    said = result.stdout.decode("utf-8", errors="replace").strip()
    answer = capability_of(said)
    if result.returncode != 0 or answer is None:
        raise BundleError(f"the photo3d helper said {said[-OUTPUT_TAIL:]!r} "
                          f"(exit {result.returncode}): "
                          + result.stderr.decode("utf-8", errors="replace")[-OUTPUT_TAIL:])
    _say(f"the photo3d helper runs; Object Capture supported here: {answer}")


def capability_of(said: str) -> bool | None:
    """``supported`` of the helper's one capability line, or None if the line is not one."""
    try:
        answer: object = json.loads(said)
    except ValueError:
        return None
    if not isinstance(answer, dict):
        return None
    line = cast("dict[str, object]", answer)
    supported = line.get("supported")
    if line.get("event") != "capability" or not isinstance(supported, bool):
        return None
    return supported


def write_icns(png: Path, target: Path) -> None:
    """A one-image .icns (the 512x512 PNG as its ic09 element); macOS scales it."""
    data = png.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", data[16:24]) != (512, 512):
        raise BundleError(f"{png} is not a 512x512 PNG")
    element = b"ic09" + struct.pack(">I", 8 + len(data)) + data
    target.write_bytes(b"icns" + struct.pack(">I", 8 + len(element)) + element)


def settings_app(app: Path) -> Path:
    """QuoteMem Settings.app, made next to QuoteMem.app; the disk image holds both."""
    return app.with_name(SETTINGS_APP)


def audit_macos(app: Path) -> None:
    """Check the complete apps, including helpers outside the Python and Node tree."""
    for bundle in (app, settings_app(app)):
        contents = bundle / "Contents"
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        priority = info.get("LSArchitecturePriority")
        if not isinstance(priority, list) or priority[:1] != ["arm64"]:
            raise BundleError(f"{bundle.name}: LSArchitecturePriority must start with arm64")
        if info.get("LSRequiresNativeExecution", True) is not True:
            raise BundleError(f"{bundle.name}: conflicting LSRequiresNativeExecution")
        launcher = contents / "MacOS" / bundle.stem
        if info.get("CFBundleExecutable") != launcher.name or not os.access(launcher, os.X_OK):
            raise BundleError(f"{bundle.name}: missing or mismatched launcher")
        images: set[Path] = set()
        for path in sorted(bundle.rglob("*")):
            if path.is_symlink():
                if not path.exists() or not path.resolve().is_relative_to(bundle.resolve()):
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
            platform = platform_of("macos-arm64")
            for runtime in (platform.python, platform.node):
                if (app / platform.root / runtime).resolve() not in images:
                    raise BundleError(f"{runtime} is not an arm64 Mach-O file")
        _say(f"{bundle.name}: arm64 first, {len(images)} Mach-O files, all include arm64")


def _app_frame(contents: Path, template: Path, script: Path, executable: str, version: str,
               minimum: tuple[int, int, int]) -> None:
    """An app's Info.plist (from ``template``), PkgInfo, launcher script and icon."""
    plist = template.read_text("utf-8")
    plist = plist.replace("@VERSION@", version).replace(
        "@MINIMUM@", ".".join(str(part) for part in minimum))
    if "@" in plist.replace("&#64;", ""):
        raise BundleError(f"{template.name} has a placeholder this script does not fill")
    (contents / "Resources").mkdir(parents=True, exist_ok=True)
    (contents / "Info.plist").write_text(plist, "utf-8", newline="\n")
    (contents / "PkgInfo").write_bytes(b"APPL????")
    launcher = contents / "MacOS" / executable
    launcher.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(script, launcher)
    launcher.chmod(0o755)
    write_icns(ICON, contents / "Resources" / "AppIcon.icns")


def make_app(app: Path, version: str, minimum: tuple[int, int, int]) -> None:
    """The parts of QuoteMem.app around its Contents/Resources tree: Info.plist, the launcher
    (packaging/macos/QuoteMem.sh as Contents/MacOS/QuoteMem) and the icon. Next to it,
    QuoteMem Settings.app (packaging/macos/Settings.sh), which opens the setup page again."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise BundleError(f"version {version!r} is not MAJOR.MINOR.PATCH")
    _app_frame(app / "Contents", MACOS / "Info.plist", MACOS / "QuoteMem.sh", "QuoteMem",
               version, minimum)
    _app_frame(settings_app(app) / "Contents", MACOS / "Settings.plist", MACOS / "Settings.sh",
               "QuoteMem Settings", version, minimum)


# --- commands -------------------------------------------------------------------------------

def build(*, platform: Platform, dist: Path, out: Path, inputs_dir: Path, entries: Sequence[Input],
          lock: Path, uv: str, run: Runner, sums_sha256: str | None = None,
          check: bool = True, cross: bool = False, swiftc: str | None = None) -> dict[str, object]:
    """Build the bundle in ``out``: the tree itself on Windows, QuoteMem.app on macOS (the tree
    is then its Contents/Resources). ``cross``: install the dependencies as uv picks them for
    the bundle's platform from this one, to check the tree on a machine that cannot run it.
    ``swiftc``: the Swift compiler for the macOS photo3d helper (default: the one on PATH)."""
    wheel, tarball, version = check_dist(dist, sums_sha256)
    if out.exists() and any(out.iterdir()):
        raise BundleError(f"{out} is not empty")
    if platform.host == "darwin" and settings_app(out).exists():
        raise BundleError(f"{settings_app(out)} exists already")
    if not lock.is_file() or not lock.with_name(BUILD_CONSTRAINTS).is_file():
        raise BundleError(f"{lock} or its {BUILD_CONSTRAINTS} is missing; "
                          "run packaging/locks/compile.sh")
    python_input = input_for(entries, "python", platform.name)
    node_input = input_for(entries, "node", platform.name)
    python_archive = fetch(python_input, inputs_dir)
    node_archive = fetch(node_input, inputs_dir)
    tree = out / platform.root
    tree.mkdir(parents=True, exist_ok=True)
    _say(f"assembling quotemem {version} for {platform.name} in {out}")
    extract_python(python_archive, tree)
    node_license = extract_node(node_archive, platform, tree)
    extract_package(tarball, tree)
    check_app(tree, version)
    major, minor = python_input.version.split(".")[:2]
    install(uv, tree / platform.python, lock, wheel, run, platform=platform, cross=cross,
            site=tree / platform.site_packages, python_version=f"{major}.{minor}")
    trim(tree, platform)
    if platform.host == "win32":
        shutil.copy2(LAUNCHER, tree / LAUNCHER.name)
        write_readme(tree)
    dists = collect_licenses(tree, platform, node_license)
    node_license.unlink()
    record = write_record(tree, platform=platform, version=version, wheel=wheel, tarball=tarball,
                          python=python_input, node=node_input, lock=lock, dists=dists)
    if not any(d.name == "quotemem" and d.version == version for d in dists):
        raise BundleError(f"quotemem {version} is not installed in the bundled Python")
    if platform.host == "win32" and sys.platform == "win32" and not cross:
        build_launchers(tree, version, out.with_name(out.name + "-csc"), run)
    elif platform.host == "win32":
        _say(f"launchers not compiled: this is {sys.platform}, they need {platform.host}")
    if platform.path_limit is not None:
        too_long = long_paths(tree, platform, f"cpython-{major}{minor}", platform.path_limit)
        if too_long:
            raise BundleError(f"{len(too_long)} paths exceed {platform.path_limit} characters, "
                              "the longest: " + "; ".join(too_long[:5]))
    native = not cross and sys.platform == platform.host
    if platform.host == "darwin" and native:
        compiler = swiftc or shutil.which("swiftc")
        if compiler is None:
            raise BundleError("swiftc is missing: Xcode or its command line tools compile the "
                              "photo3d helper")
        build_photo3d(tree, platform, run, compiler)
    elif platform.host == "darwin":
        _say(f"photo3d helper not compiled: this is {sys.platform}, it needs {platform.host}")
    if platform.host == "darwin":
        report = check_macho(tree, platform)
        problems = [*foreign_wheels(tree / platform.site_packages), *report.problems]
        if problems:
            raise BundleError(f"{len(problems)} problems with macOS code: "
                              + "; ".join(problems[:5]))
        make_app(out, version, report.minimum)
        audit_macos(out)
        _say(f"{report.files} Mach-O files, all arm64; macOS "
             f"{'.'.join(map(str, report.minimum))} or later; {len(report.unsigned)} unsigned")
    if check and native:
        check_runs(tree, platform, version)
        if platform.host == "darwin":
            check_photo3d(tree)
    elif check:
        _say(f"not started: this is {sys.platform}, the bundle is for {platform.host}")
    files = [p for p in out.rglob("*") if p.is_file()]
    unlicensed = sum(1 for d in dists if not d.licenses)
    _say(f"done: {len(files)} files, {sum(p.stat().st_size for p in files) / 2**20:.1f} MiB, "
         f"{len(dists)} distributions, {unlicensed} without a licence file")
    return record


def main(argv: Sequence[str] | None = None) -> int:
    # Paths may hold characters the console's code page cannot show (a GBK console, for one).
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        prog="build_bundle.py", description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    fetch_cmd = sub.add_parser("fetch", help="download the pinned inputs")
    fetch_cmd.add_argument("--platform", required=True)
    fetch_cmd.add_argument("--to", type=Path, required=True)
    fetch_cmd.add_argument("--name", action="append", help="only this input (repeatable)")
    build_cmd = sub.add_parser("build", help="assemble the bundle tree")
    build_cmd.add_argument("--platform", required=True)
    build_cmd.add_argument("--dist", type=Path, required=True)
    build_cmd.add_argument("--out", type=Path, required=True)
    build_cmd.add_argument("--inputs", type=Path)
    build_cmd.add_argument("--sums-sha256")
    build_cmd.add_argument("--uv", default=shutil.which("uv") or "uv")
    build_cmd.add_argument("--no-check", action="store_true", help="do not start the bundle")
    audit_cmd = sub.add_parser("audit-macos", help="check both apps for native arm64 support")
    audit_cmd.add_argument("app", type=Path)
    zip_cmd = sub.add_parser("zip", help="pack a built Windows tree as the release zip")
    zip_cmd.add_argument("--tree", type=Path, required=True)
    zip_cmd.add_argument("--out", type=Path, required=True)
    build_cmd.add_argument("--cross", action="store_true",
                           help="install for the bundle's platform from this one (a check only)")
    args = parser.parse_args(argv)
    try:
        if args.command == "audit-macos":
            audit_macos(args.app.resolve())
            return 0
        if args.command == "zip":
            made = zip_tree(args.tree.resolve(), args.out.resolve(), zip_time())
            _say(f"{made} ({made.stat().st_size} bytes, SHA-256 {sha256_of(made)})")
            return 0
        platform = platform_of(args.platform)
        entries = parse_inputs(INPUTS.read_text("utf-8"))
        if args.command == "fetch":
            names = args.name or [e.name for e in entries if e.platform == platform.name]
            for name in names:
                print(fetch(input_for(entries, name, platform.name), args.to))
            return 0
        out = args.out.resolve()
        build(platform=platform, dist=args.dist.resolve(), out=out,
              inputs_dir=(args.inputs or out.with_name(out.name + "-inputs")).resolve(),
              entries=entries, lock=LOCKS / f"{platform.name}.txt", uv=args.uv,
              run=run_checked, sums_sha256=args.sums_sha256, check=not args.no_check,
              cross=args.cross)
    except BundleError as exc:
        print(f"build_bundle: error: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
