"""Where the agent service listens, and how its clients on this computer find it.

The service listens on ``127.0.0.1:28765`` (`DEFAULT_PORT`) unless ``--port`` says
otherwise. Once its store is open it records its address in ``<data-dir>/service.json``
(`record_address`), and who works with that folder reads it when ``QUOTEMEM_URL`` is not
set. The ``quotemem`` client commands use the address at any port (`recorded_url`). The
plugins use it only on the default port or `EARLIER_DEFAULT_PORT`: they keep their queued
memories and forgets by the service's address, and these two name one owner
(``integrations/core/capture.mjs`` ``ownerKey``). ``QUOTEMEM_URL`` (or ``--url``) always wins.

The private file holds the URL, process id, boot and record times, Linux start ticks,
release, and a random nonce. The service syncs a staged file before renaming it into place.
A reader accepts a private regular file of at most `MAX_RECORD_BYTES` from this boot
that names a loopback HTTP address (127.0.0.1 or ::1) with a port. On POSIX the process
that wrote the record still runs as this user. On Windows the listener proves it holds
the nonce.

A ``QUOTEMEM_URL`` on the earlier default address (`is_earlier_default_url`) names the service on
this computer and follows the record the same way. The service removes the
file when it stops, only while the file is still its own.

A port the service cannot bind stops ``quotemem serve`` with ``port_in_use``
(`bind_problem`): the message names the program that holds the port when the operating
system tells (`port_holder`), or Windows's reserved port ranges, and the overrides.
"""

from __future__ import annotations

import calendar
import contextlib
import errno
import hmac
import http.client
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Final, cast

from quotemem.core.platform_files import open_private_file

DEFAULT_PORT: Final = 28765
"""Where ``quotemem serve`` listens and its clients look unless told otherwise."""

EARLIER_DEFAULT_PORT: Final = 8765
"""The default port of releases up to 0.3.5."""

RECORD_FILE: Final = "service.json"
"""The service's address record in its data directory."""

MAX_RECORD_BYTES: Final = 4096

_RECORDED_URL: Final = re.compile(r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})", re.ASCII)
_EARLIER_DEFAULT_URL: Final = re.compile(
    rf"http://(127\.0\.0\.1|localhost|\[::1\]):{EARLIER_DEFAULT_PORT}/*", re.ASCII | re.IGNORECASE)
_LOOKUP_SECONDS: Final = 3.0
_RECORD_PROOF_SECONDS: Final = 0.75
_RECORD_NONCE: Final = re.compile(r"[a-f0-9]{32}", re.ASCII)
_BOOT_SLACK_MS: Final = 120_000
"""Two boot times this far apart are two boots (the plugins' ``proc.mjs`` uses the same)."""
_START_SLACK_MS: Final = 60_000
"""A process that started this long after a record was written is not its writer. The margin
covers a clock set back or forward between the two (macOS's ``ps`` counts start times from
the boot time, which moves with the clock) and whole seconds."""
_PS_START: Final = re.compile(
    r"[A-Z][a-z]{2} ([A-Z][a-z]{2}) +([0-9]{1,2}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) ([0-9]{4})",
    re.ASCII)
_MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                  "Dec")


def is_earlier_default_url(url: str) -> bool:
    """Whether ``url`` is the default address of releases up to 0.3.5: plain ``http`` on this
    computer (``127.0.0.1``, ``localhost`` or ``[::1]``) at `EARLIER_DEFAULT_PORT`, with no
    path. Set as ``QUOTEMEM_URL`` it names the service on this computer, as it did when it was
    the default: the clients use the running service's recorded address instead when there is
    one (``integrations/core/autostart.mjs`` ``setAddress``)."""
    return _EARLIER_DEFAULT_URL.fullmatch(url.strip()) is not None


def address_url(host: str, port: int) -> str | None:
    """The URL a client on this computer uses for a service listening on ``host:port``.

    ``127.0.0.1``, ``localhost`` and every IPv4 address (``0.0.0.0``) are reached at
    ``127.0.0.1``; ``::1`` and every IPv6 address (``::``, IPv6 only) at ``[::1]``. Any
    other host (another loopback address, a network address) gets None: no record.
    """
    text = host.strip().strip("[]").lower()
    if not 0 < port <= 65535:
        return None
    if text in {"127.0.0.1", "localhost", "0.0.0.0"}:
        return f"http://127.0.0.1:{port}"
    if text in {"::1", "::"}:
        return f"http://[::1]:{port}"
    return None


def record_address(data_dir: Path, url: str, *, release: str) -> str:
    """Write ``<data-dir>/service.json`` for this process; its nonce (for `remove_address`).

    Raises:
        OSError: When the file cannot be written; the caller decides whether that matters.
        QuoteMemError: ``workspace_unsafe`` when the staged file is not private.
    """
    nonce = secrets.token_hex(16)
    fields: dict[str, object] = {"format_version": 1, "url": url, "pid": os.getpid(),
                                 "nonce": nonce, "release": release,
                                 "started_at_ms": int(time.time() * 1000)}
    boot = boot_time_ms()
    if boot is not None:
        fields["boot_ms"] = boot
    ticks = linux_start_ticks(os.getpid())
    if ticks is not None:
        fields["start_ticks"] = ticks
    body = json.dumps(fields, sort_keys=True) + "\n"
    path = data_dir / RECORD_FILE
    staged = data_dir / f"{RECORD_FILE}.{os.getpid()}.{nonce[:8]}.tmp"
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        _replace(staged, path)
    except BaseException:
        with contextlib.suppress(OSError):
            staged.unlink()
        raise
    return nonce


def _replace(source: Path, target: Path) -> None:
    # Windows refuses a rename over a file another process has open without delete
    # sharing (a reader at that moment); such a reader is done within milliseconds.
    for attempt in range(20):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.05)


def remove_address(data_dir: Path, nonce: str) -> bool:
    """Remove ``<data-dir>/service.json`` when it is still the one ``nonce`` wrote."""
    record = _read_record(data_dir / RECORD_FILE)
    if record is None or record.get("nonce") != nonce or record.get("pid") != os.getpid():
        return False
    with contextlib.suppress(FileNotFoundError):
        (data_dir / RECORD_FILE).unlink()
    return True


def _read_record(path: Path) -> dict[str, object] | None:
    try:
        # Non-blocking: a FIFO in its place opens at once (and is refused below).
        descriptor = open_private_file(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except (OSError, ValueError):  # missing, a link, or not private (QuoteMemError)
        return None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        return None
    with os.fdopen(descriptor, "rb") as stream:
        raw = stream.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return cast(dict[str, object], record) if isinstance(record, dict) else None


def recorded_url(data_dir: Path) -> str | None:
    """The URL of the running service whose record is in ``data_dir``, or None (module
    docstring)."""
    record = _read_record(data_dir / RECORD_FILE)
    if record is None:
        return None
    url, pid = record.get("url"), record.get("pid")
    if not isinstance(url, str) or type(pid) is not int or pid <= 0:
        return None
    match = _RECORDED_URL.fullmatch(url)
    if match is None:
        return None
    port = int(match[2])
    if port > 65535:
        return None
    windows = sys.platform == "win32"
    if (not windows and not process_running(pid, own=True)) or _record_outlived(record, pid):
        return None
    if windows:
        nonce = record.get("nonce")
        if not isinstance(nonce, str) or not _RECORD_NONCE.fullmatch(nonce):
            return None
        if not _listener_matches_record(match[1].strip("[]"), port, nonce):
            return None
    return url


def address_proof(nonce: str, challenge: str) -> str:
    """Return a loopback listener's proof of the address record for this challenge.

    Args:
        nonce: The random nonce in the service's address record.
        challenge: Fresh lowercase hex sent by the reader.

    Returns:
        The hex HMAC-SHA256 of the address proof domain and challenge, keyed by the nonce.
    """
    message = b"quotemem-address-proof\0" + challenge.encode("ascii")
    return hmac.digest(nonce.encode("ascii"), message, "sha256").hex()


def _listener_matches_record(host: str, port: int, nonce: str) -> bool:
    challenge = secrets.token_hex(16)
    client = http.client.HTTPConnection(host, port, timeout=_RECORD_PROOF_SECONDS)
    try:
        client.request("GET", "/agent/listener", headers={"x-quotemem-challenge": challenge})
        with client.getresponse() as response:
            proof = response.getheader("x-quotemem-address-proof", "")
            return response.status == 200 and hmac.compare_digest(
                proof.encode("latin-1"), address_proof(nonce, challenge).encode("ascii"))
    except (OSError, http.client.HTTPException):
        return False
    finally:
        client.close()


def _record_outlived(record: dict[str, object], pid: int) -> bool:
    """Whether the live process with ``pid`` is not the one that wrote ``record``: the record
    is from an earlier boot, or that process started after the record was written (on Linux:
    its start in clock ticks since boot differs from the record's). False when it cannot be
    told."""
    boot, ticks, since = (record.get(key) for key in ("boot_ms", "start_ticks", "started_at_ms"))
    now_boot = boot_time_ms()
    if type(boot) is int and now_boot is not None and abs(boot - now_boot) > _BOOT_SLACK_MS:
        return True
    if sys.platform == "win32" or pid == os.getpid():
        return False
    if type(ticks) is int:
        current = linux_start_ticks(pid)
        if current is not None:
            return current != ticks
    if type(since) is int:
        started = process_started_ms(pid)
        return started is not None and started > since + _START_SLACK_MS
    return False


def boot_time_ms() -> int | None:
    """When this computer started (ms since the epoch) on Linux and Windows; None elsewhere or
    when it cannot be read. It moves by the clock's own corrections only."""
    now = time.time() * 1000
    try:
        if sys.platform.startswith("linux"):
            uptime = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
            return int(now - uptime * 1000)
        if sys.platform == "win32":
            return int(now - _windows_uptime_ms())
    except (OSError, ValueError, IndexError):
        return None
    return None


def linux_start_ticks(pid: int) -> int | None:
    """Linux: when the process started, in clock ticks since boot (``/proc/<pid>/stat``, field
    22); None elsewhere or when it cannot be read."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        ticks = int(text[text.rindex(")") + 2:].split(" ")[19])
    except (OSError, ValueError, IndexError):
        return None
    return ticks if ticks >= 0 else None


def process_started_ms(pid: int) -> int | None:
    """When the process with ``pid`` started (ms since the epoch), or None when it cannot be
    told. Linux reads /proc, Windows asks the process, macOS and the BSDs ask ``ps``."""
    try:
        if sys.platform.startswith("linux"):
            ticks, boot = linux_start_ticks(pid), boot_time_ms()
            if ticks is None or boot is None:
                return None
            return boot + ticks * 1000 // os.sysconf("SC_CLK_TCK")
        if sys.platform == "win32":
            return _windows_started_ms(pid)
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=_LOOKUP_SECONDS, check=False,
                             env={"PATH": os.environ.get("PATH", "/bin:/usr/bin"),
                                  "LC_ALL": "C", "TZ": "UTC0"}).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    match = _PS_START.fullmatch(out.strip())
    if match is None or match.group(1) not in _MONTHS:
        return None
    month, day, hour, minute, second, year = match.groups()
    moment = (int(year), _MONTHS.index(month) + 1, int(day), int(hour), int(minute),
              int(second), 0, 0, 0)
    return calendar.timegm(moment) * 1000


def process_running(pid: int, *, own: bool = False) -> bool:
    """Whether a process with this id runs; with ``own``, only a process of this user counts
    (else a process of another user counts too)."""
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        return _windows_process_running(pid, own=own)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return not own
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:
        return False
    return True


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel32.GetProcessTimes.argtypes = (
        (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4)
    _kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    _advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.HANDLE))
    _advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    _advapi32.GetLengthSid.argtypes = (ctypes.c_void_p,)
    _advapi32.GetLengthSid.restype = wintypes.DWORD
    _QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    _TOKEN_QUERY = 0x0008
    _TOKEN_USER = 1  # TokenUser: the SID the process runs as
    _EPOCH_AS_FILETIME = 116444736000000000

    def _windows_uptime_ms() -> int:
        return int(_kernel32.GetTickCount64())

    def _windows_user(process: int) -> bytes | None:
        """The SID the process with this handle runs as, or None when it cannot be read."""
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD(0)
            _advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if not _advapi32.GetTokenInformation(token, _TOKEN_USER, buffer, size,
                                                 ctypes.byref(size)):
                return None
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER.User.Sid
            return ctypes.string_at(sid, _advapi32.GetLengthSid(sid)) if sid else None
        finally:
            _kernel32.CloseHandle(token)

    def _windows_process_running(pid: int, *, own: bool) -> bool:
        # os.kill(pid, 0) would end the process on Windows: ask for its exit code instead.
        handle = _kernel32.OpenProcess(_QUERY_LIMITED, False, pid)
        if not handle:
            # ERROR_ACCESS_DENIED: it exists, as a process this user may not query.
            return not own and ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD()
            if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:
                return False  # it has exited (259: STILL_ACTIVE)
            if not own:
                return True
            # An elevated token may query other users' processes: compare the user's SID.
            mine = _windows_user(_kernel32.GetCurrentProcess())
            theirs = _windows_user(handle)
            return mine is not None and theirs == mine
        finally:
            _kernel32.CloseHandle(handle)

    def _windows_started_ms(pid: int) -> int | None:
        handle = _kernel32.OpenProcess(_QUERY_LIMITED, False, pid)
        if not handle:
            return None
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not _kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                             ctypes.byref(kernel), ctypes.byref(user)):
                return None
            value = (created.dwHighDateTime << 32) | created.dwLowDateTime
            return (value - _EPOCH_AS_FILETIME) // 10_000
        finally:
            _kernel32.CloseHandle(handle)


_NOT_HERE: Final = frozenset({errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT, 10047, 10049})
"""What a system says of an address that is not its own; the last two are Windows's numbers."""


def of_this_computer(host: str) -> bool:
    """Whether ``host`` is an address of this computer, or a name for one, whatever the port."""
    try:
        infos = socket.getaddrinfo(host, 0, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except (OSError, UnicodeError):
        return False
    for family, kind, proto, _name, address in infos:
        try:
            with socket.socket(family, kind, proto) as probe:
                probe.bind(address)
        except OSError as error:
            if (getattr(error, "winerror", None) or error.errno) in _NOT_HERE:
                continue
        return True
    return False


def bind_problem(host: str, port: int) -> str | None:
    """Why ``host:port`` cannot be bound now, as a message naming the fix; None when it can.

    A port another program holds names that program when the operating system tells
    (`port_holder`); a port Windows reserves names its reserved ranges.
    """
    if port == 0:
        return None
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except OSError:
        return None
    for family, kind, proto, _name, address in infos:
        with socket.socket(family, kind, proto) as probe:
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(address)
            except OSError as error:
                return _problem_text(error, host, port)
    return None


def _problem_text(error: OSError, host: str, port: int) -> str:
    fixes = ("start it on another port with `quotemem serve --port <port>` and set "
             "QUOTEMEM_URL=http://127.0.0.1:<port> in ~/.quotemem/env (the plugins then start "
             "it there)")
    code = getattr(error, "winerror", None) or error.errno
    if code in {errno.EADDRINUSE, 10048}:
        holder = port_holder(port)
        by = f" by {holder}" if holder else " by another program"
        return f"Port {port} on {host} is in use{by}. Stop that program, or: {fixes}."
    if code in {errno.EACCES, 10013}:
        reserved = (" Windows may reserve it (see `netsh interface ipv4 show excludedportrange "
                    "protocol=tcp`).") if os.name == "nt" else ""
        return f"Port {port} on {host} cannot be used by this user.{reserved} To fix it, {fixes}."
    name = errno.errorcode.get(error.errno or 0, "error")
    return f"Port {port} on {host} cannot be bound ({name}). To fix it, {fixes}."


def port_holder(port: int) -> str | None:
    """The program and user listening on a TCP ``port`` of this computer, as text, or None.

    Linux reads /proc (the program only for this user's own processes), macOS asks lsof,
    Windows asks netstat and tasklist. Never raises; each lookup is bounded.
    """
    try:
        if sys.platform.startswith("linux"):
            return _linux_holder(port)
        if sys.platform == "darwin":
            return _lsof_holder(port)
        if os.name == "nt":
            return _windows_holder(port)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def _describe(program: str | None, pid: int | None, user: str | None) -> str | None:
    parts = [f"pid {pid}"] if pid else []
    if user:
        parts.append(f"user {user}")
    if program:
        return f"{program} ({', '.join(parts)})" if parts else program
    return f"a program of user {user}" if user else (f"pid {pid}" if pid else None)


def _linux_holder(port: int) -> str | None:
    inodes: dict[str, int] = {}
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(table).read_text(encoding="ascii").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            listening = len(fields) > 9 and fields[3] == "0A"  # TCP_LISTEN
            if listening and int(fields[1].rsplit(":", 1)[1], 16) == port:
                inodes[fields[9]] = int(fields[7])
    if not inodes:
        return None
    inode, uid = next(iter(inodes.items()))
    user: str | None
    try:
        import pwd

        user = pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        user = str(uid)
    target = f"socket:[{inode}]"
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if any(os.readlink(fd) == target for fd in (entry / "fd").iterdir()):
                program = (entry / "comm").read_text(encoding="utf-8").strip() or None
                return _describe(program, int(entry.name), user)
        except OSError:
            continue
    return _describe(None, None, user)


def _lsof_holder(port: int) -> str | None:
    out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-FpcL"],
                         capture_output=True, text=True, timeout=_LOOKUP_SECONDS,
                         check=False).stdout
    fields = {line[0]: line[1:] for line in reversed(out.splitlines()) if line}
    pid = int(fields["p"]) if fields.get("p", "").isdigit() else None
    return _describe(fields.get("c") or None, pid, fields.get("L") or None)


def _windows_holder(port: int) -> str | None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                         timeout=_LOOKUP_SECONDS, check=False, creationflags=flags).stdout
    out += subprocess.run(["netstat", "-ano", "-p", "TCPv6"], capture_output=True, text=True,
                          timeout=_LOOKUP_SECONDS, check=False, creationflags=flags).stdout
    pid = None
    for line in out.splitlines():
        fields = line.split()
        if (len(fields) >= 5 and fields[0] == "TCP" and fields[3] == "LISTENING"
                and fields[1].rsplit(":", 1)[-1] == str(port) and fields[4].isdigit()):
            pid = int(fields[4])
            break
    if pid is None:
        return None
    listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=_LOOKUP_SECONDS,
                             check=False, creationflags=flags).stdout.strip()
    program = listing.split('","', 1)[0].strip('"') if listing.startswith('"') else None
    return _describe(program, pid, None)
