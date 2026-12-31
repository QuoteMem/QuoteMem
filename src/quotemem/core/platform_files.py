"""Private workspace files and process ownership on POSIX and Windows.

One predicate says who may open a file or folder of QuoteMem's: this user, and what may open
everything anyway (root; on Windows the system and the administrators). `_reason` checks it on
a held object, by its owner and mode or by its owner and DACL. What is QuoteMem's and lets
others in is closed to them through the same held object, and checked again; its content is not
touched. That holds at a start and in the middle of a run, whoever opened it: the program that
made the folder, a copy, a sandbox, a backup. What belongs to somebody else, is a link, has a
second name, or lies in a folder that holds other things than QuoteMem's and is open to others
is refused, with its reason (`WorkspaceUnsafe`).

Anchored native operations use retained NT directory handles; write-capable file and directory
handles use FlushFileBuffers. Unsupported flushes fail closed, never silently succeed.
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import stat
import struct
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from functools import cache
from importlib import import_module
from pathlib import Path, WindowsPath
from typing import Any, Final, Literal
from urllib.parse import quote

from quotemem.core.errors import QuoteMemError

OWNER_LOCK_NAME = "memory.db.lock"
NEW_FILES_NOT_OWNED = ("New files would not be owned by this Windows user; run QuoteMem "
                       "from a normal, non-elevated terminal")

_REPLACING = threading.Lock()
"""Held while `replace_private` writes: its unfinished copy has one name per file."""

_EXTENDED = "\\\\?\\"
# Reserve a separator and 64 code units for the Windows wide-character API.
# workspace\.aml-probe-<32 hex digits>.db-journal takes all 64.
_STORE_PATH_LIMIT = 260 - 65


def storage_path(path: Path) -> Path:
    """Leave room for store files, including the startup probe's rollback journal.

    Win32 verbatim paths must be absolute. Do not resolve the final component
    since the privacy check must see reparse points.
    """
    if not isinstance(path, WindowsPath):
        return path
    absolute = Path(os.path.abspath(path.expanduser()))
    if (len(absolute.drive) != 2
            or len(str(absolute).encode("utf-16-le")) < 2 * _STORE_PATH_LIMIT):
        return path
    return Path(_EXTENDED + str(absolute))


def tree_path(path: Path) -> Path:
    """Name a folder so that everything below it stays in reach.

    Windows limits ordinary paths to 260 characters. A walk or a removal meets files
    far below a folder whose own name is short.
    """
    if not isinstance(path, WindowsPath):
        return path
    text = os.path.abspath(path)
    if text.startswith((_EXTENDED, "\\\\.\\")):
        return path
    if text.startswith("\\\\"):
        return Path(_EXTENDED + "UNC\\" + text[2:])
    return Path(_EXTENDED + text)


def local_path(path: Path) -> Path:
    """Keep the public path and stored identity independent of the Win32 I/O prefix."""
    if len(path.drive) == 6 and path.drive.startswith(_EXTENDED):
        return Path(str(path).removeprefix(_EXTENDED))
    return path


def local_uri(path: Path) -> str:
    """Return the canonical file URI stored by HeavenBase."""
    return local_path(path).as_uri()


def sqlite_uri(path: Path, query: str = "", *, private_wal: bool = False) -> str:
    """Encode the native database name, leaving room for SQLite's adjacent journal.

    SQLite decodes the URI before calling Windows. A literal question mark would
    start the query and Path.as_uri would treat the prefix as a network host.
    A private WAL reader keeps its index in memory without locking the database.
    """
    if path.drive.startswith(_EXTENDED):
        # The default Windows VFS still limits the UTF-8 file name to 1040
        # bytes, independently of Windows accepting the extended name.
        name = "file:" + quote(str(path), safe="")
        vfs = "win32-longpath-none" if private_wal else "win32-longpath"
        return name + "?vfs=" + vfs + ("&" + query if query else "")
    if private_wal:
        vfs = "win32-none" if os.name == "nt" else "unix-none"
        query = "vfs=" + vfs + ("&" + query if query else "")
    return path.absolute().as_uri() + ("?" + query if query else "")


def in_shell(path: Path | str) -> str:
    """``path`` in a command that a message tells the user to run, quoted for this computer's
    shell. On Windows a backslash separates folders and escapes nothing, and a name holds no
    quotation mark."""
    return f'"{path}"' if os.name == "nt" else shlex.quote(str(path))


STORE_IN_USE = ("Another QuoteMem process is using this data directory; stop it (`quotemem stop` "
                "stops the memory service), or name another folder with --data-dir")
"""What a command or a start says of a folder whose lock another process holds."""


type UnsafeReason = Literal[
    "link", "other_owner", "shared", "no_access", "no_rights", "network_drive", "elevated",
    "sandboxed", "path_too_long",
]
"""Why QuoteMem does not keep memories somewhere:

- ``link``: a link, a file with a second name, another kind of entry, or one put in its place;
- ``other_owner``: it belongs to another account;
- ``shared``: other accounts may open it, and it is not QuoteMem's to close;
- ``no_access``: this account may not read, write and protect it;
- ``no_rights``: its file system keeps no access rights;
- ``network_drive``: it is on a network or distributed file system;
- ``elevated``: the files of this process would not belong to its user;
- ``sandboxed``: this process may not open what only its user may;
- ``path_too_long``: the system takes no path of this length.
"""


class WorkspaceUnsafe(QuoteMemError):
    """``workspace_unsafe`` with its reason and place, for a program that shows it to a person.

    Attributes:
        reason: What is wrong.
        path: The file or folder; None when the message is not about one.
    """

    def __init__(self, reason: UnsafeReason, message: str, path: Path | None = None) -> None:
        super().__init__("workspace_unsafe", message)
        self.reason: UnsafeReason = reason
        self.path = None if path is None else local_path(path)


def _refused(reason: UnsafeReason, path: Path | None = None, *,
             directory: bool = False, protected: bool = False) -> WorkspaceUnsafe:
    """The refusal of a file or folder, with what is wrong with it and what to do."""
    kind = "folder" if directory else "file"
    what = f"a {kind} of the memory" if path is None else str(local_path(path))
    name = in_shell("<the folder>" if path is None else local_path(path))
    if reason == "link":
        said = f"{what} is a link, has a second name or is no ordinary {kind}. " + (
            "Put the folder itself in its place. When it is the one that you named with "
            "--data-dir, you can name the folder behind the link instead" if directory
            else "Put a copy of the file itself in its place")
    elif reason == "shared":
        said = f"{what} can be opened by other accounts of this computer"
        if directory:
            said += (". It is a protected folder (home, a parent of home or a disk root)"
                     if protected else ". It holds files that are not QuoteMem's or cannot be "
                     "identified as its own")
            said += ", so its rights were left as they are"
        elif path is not None and os.name != "nt":
            said += f". If this file is for you alone, run `chmod go-rwx {name}`"
    elif reason == "other_owner":
        said = f"{what} belongs to another account. " + (
            _icacls(name, directory, owner=True) if os.name == "nt"
            else f'Make yours its owner: `sudo chown -R "$USER" {name}`')
    elif reason == "no_access":
        said = f"Your account lacks rights to {what}" + (
            f", or an entry there denies some. {_icacls(name, directory)}" if os.name == "nt"
            else f". Give them back with {_chmod(name, directory)}")
    elif reason == "sandboxed":
        said = ("QuoteMem runs in the sandbox of another program, and that sandbox may not open "
                f"what only your account can open, as {what} would be. Its rights were left as "
                "they are. Start QuoteMem outside the sandbox")
    else:
        said = (f"The rights of {what} cannot be changed, as on a disk formatted as FAT or exFAT "
                "and on some network drives, so other accounts of this computer could read the "
                "memories")
    if reason == "no_rights":
        said += ". Name a folder on a disk of this computer that keeps rights with --data-dir"
    elif reason not in ("link", "sandboxed"):
        alone = reason == "shared" and (directory or path is None or os.name == "nt")
        said += (". Name" if alone else ". Or name") + (
            " an empty folder for the memories with --data-dir")
        if reason == "shared" and directory:
            said += ". An empty folder starts a new store and does not move existing memories"
    return WorkspaceUnsafe(reason, said if path is not None else said[0].upper() + said[1:], path)


_EARLY_FOLDERS: Final = frozenset({"workspace", "log", "rebuild"})
"""The folders a start can make before taking the lock."""
_BESIDE_A_REBUILD: Final = frozenset({"main-user", "settings.json", "kept-secrets.json"})
"""What the preparation of a rebuild takes along of the old folder, before it makes a store."""
REBUILD_FILES: Final = frozenset({
    "preparing", "journal.key", "journal.jsonl", "journal.jsonl.photos", "state.json",
})
"""Files a preparation writes in the rebuild folder."""
_UNFINISHED: Final = re.compile(r"(.+)\.tmp|\.(.+)\.\d+\.partial")
OF_THE_SYSTEM: Final = frozenset({".DS_Store", "desktop.ini", "Thumbs.db"})
"""The files that a file manager leaves in the folders it shows."""
_STORE_FILES: Final = (OWNER_LOCK_NAME, "hb-system.db")


def rebuild_file_name(name: str) -> str:
    """The final name of a complete or unfinished file of a rebuild."""
    cut = _UNFINISHED.fullmatch(name)
    return name if cut is None else cut[1] or cut[2]


def _protected_places(path: Path) -> frozenset[Path]:
    """The home folder, its ancestors and the disk root, even when they are empty."""
    root = Path(local_path(path).absolute().anchor)
    home = Path(os.path.expanduser("~"))
    if not home.is_absolute():
        return frozenset({root})
    home = home.resolve()
    return frozenset({root, home, *home.parents})


def _ordinary(path: Path, *, directory: bool = False) -> bool:
    """Only an ordinary folder or a file with a single name can identify a store."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if os.name == "nt":
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
    if directory:
        return stat.S_ISDIR(info.st_mode) and (os.name == "nt" or not os.path.ismount(path))
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _before_lock(folder: Path) -> bool:
    """Before the first lock, every entry must belong to a start or a rebuild."""
    names = set(os.listdir(folder))
    files = OF_THE_SYSTEM | {"token"}
    if "rebuild" in names:
        files |= _BESIDE_A_REBUILD
    if not names <= files | _EARLY_FOLDERS:
        return False
    if not all(_ordinary(folder / name) for name in names & files):
        return False
    for name in names & _EARLY_FOLDERS:
        child = folder / name
        if not _ordinary(child, directory=True):
            return False
        entries = set(os.listdir(child))
        if not all(_ordinary(child / item) for item in entries):
            return False
        entries -= OF_THE_SYSTEM
        if name == "workspace" and entries:
            return False
        if name == "log":
            from quotemem.core.service_log import is_log_file

            if not all(map(is_log_file, entries)):
                return False
        if name == "rebuild":
            if not all(rebuild_file_name(item) in REBUILD_FILES for item in entries):
                return False
            if names & _BESIDE_A_REBUILD and not entries & {"preparing", "state.json"}:
                return False
    return True


def _require_ours(path: Path, reason: UnsafeReason, *, directory: bool) -> None:
    """Only a new data folder, a store or a folder in one can be closed to others."""
    folder = storage_path(local_path(path if directory else path.parent).resolve())
    protected = _protected_places(folder)
    for place in (folder, *folder.parents):
        if local_path(place) in protected:
            raise _refused(reason, path, directory=directory, protected=place == folder)
        if not _ordinary(place, directory=True):
            break
        for root in (place, place / "workspace"):
            if root != place and not _ordinary(root, directory=True):
                continue
            if any(_ordinary(root / name) for name in _STORE_FILES):
                return
        if place == folder:
            with suppress(OSError):
                if _before_lock(folder):
                    return
    raise _refused(reason, path, directory=directory)


_CLOSABLE: Final[frozenset[UnsafeReason]] = frozenset(
    {"shared", "no_access"} if os.name == "nt" else {"shared"})
"""What `_close` repairs. On Windows it writes the whole DACL, also this user's own part; on
POSIX a right that the user took from themselves is not given back."""
_closings = 0

_SYSTEM: Final = "S-1-5-18"
_ADMINISTRATORS: Final = "S-1-5-32-544"
_OWNER_RIGHTS: Final = "S-1-3-4"
_CREATOR_OWNER: Final = "S-1-3-0"


def _access_reason(
    user: str, owner: str, entries: Sequence[tuple[int, int, int, str]] | None,
) -> UnsafeReason | None:
    """Why a Windows file or folder is not this user's alone; None when it is.

    The system and the administrators may own it and have rights to it: they can open every
    file of the computer anyway, and an elevated program makes folders that belong to them.
    Any other account, group, capability or unfamiliar entry is somebody else. This user holds
    every right, by an own entry or as the owner.

    Args:
        user: The SID of this user.
        owner: The SID of the owner.
        entries: Type, flags, mask and SID of each entry of the DACL; None without a DACL, which
            lets everybody in.
    """
    trusted = (user, _SYSTEM, _ADMINISTRATORS)
    if owner not in trusted:
        return "other_owner"
    if entries is None:
        return "shared"
    granted = 0
    for kind, flags, mask, sid in entries:
        only_children = bool(flags & 0x08)  # INHERIT_ONLY_ACE
        if kind == 1:
            return "no_access"  # A denial, maybe of a group this user is in.
        if kind != 0 or sid not in (*trusted, _OWNER_RIGHTS) and not (
                sid == _CREATOR_OWNER and only_children):
            return "shared"
        if not only_children and (sid == user or sid == _OWNER_RIGHTS and owner == user):
            granted |= mask
    return None if granted & 0x001F01FF == 0x001F01FF else "no_access"  # FILE_ALL_ACCESS


def closings() -> int:
    """How many files and folders of QuoteMem's this process closed to other accounts; a folder
    counts once with everything in it."""
    return _closings


if os.name == "nt":
    import ctypes
    import msvcrt

    _file = import_module("win32file")
    _security = import_module("win32security")
    _api = import_module("win32api")
    _types = import_module("pywintypes")
    _nt = ctypes.WinDLL("ntdll")
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _access_check = ctypes.WinDLL("advapi32").AccessCheck

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort),
                    ("Buffer", ctypes.c_void_p)]

    class _ObjectAttributes(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ulong), ("RootDirectory", ctypes.c_void_p),
                    ("ObjectName", ctypes.POINTER(_UnicodeString)),
                    ("Attributes", ctypes.c_ulong), ("SecurityDescriptor", ctypes.c_void_p),
                    ("SecurityQualityOfService", ctypes.c_void_p)]

    class _IOStatus(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]

    _nt.NtCreateFile.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_ulong,
        ctypes.POINTER(_ObjectAttributes), ctypes.POINTER(_IOStatus), ctypes.c_void_p,
        ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_void_p, ctypes.c_ulong]
    _nt.NtCreateFile.restype = ctypes.c_long
    _nt.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
    _nt.RtlNtStatusToDosError.restype = ctypes.c_ulong
    _nt.NtQueryDirectoryFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.POINTER(_IOStatus), ctypes.c_void_p, ctypes.c_ulong,
        ctypes.c_ulong, ctypes.c_ubyte, ctypes.c_void_p, ctypes.c_ubyte]
    _nt.NtQueryDirectoryFile.restype = ctypes.c_long
    _nt.NtSetInformationFile.argtypes = [ctypes.c_void_p, ctypes.POINTER(_IOStatus),
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    _nt.NtSetInformationFile.restype = ctypes.c_long
    _kernel.SetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_ulong]
    _kernel.SetFileInformationByHandle.restype = ctypes.c_int
    _kernel.GetVolumeInformationByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
        ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
        ctypes.c_wchar_p, ctypes.c_ulong]
    _kernel.GetVolumeInformationByHandleW.restype = ctypes.c_int
    _access_check.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int)]
    _access_check.restype = ctypes.c_int

    def _status(status: int) -> None:
        if status < 0:
            raise ctypes.WinError(_nt.RtlNtStatusToDosError(status))

    def _open_at(
        parent: int, name: str, access: int, disposition: int = 1, *, directory: bool = False,
        sharing: int = 7,
    ) -> int:
        # One basename only: the retained RootDirectory is the namespace anchor.
        if not name or name in {".", ".."} or any(c in name for c in "/\\:\x00"):
            raise ValueError("Anchored native open requires one ordinary basename")
        if len(name.encode("utf-16-le")) > 65532:
            raise ValueError("Native basename is too long")
        security = None if disposition == 1 else ctypes.create_string_buffer(  # FILE_OPEN
            bytes(_private_attributes(directory).SECURITY_DESCRIPTOR))
        return _descriptor(_nt_open(
            msvcrt.get_osfhandle(parent), name, access, disposition, directory=directory,
            sharing=sharing, security=None if security is None else ctypes.addressof(security),
        ), access)

    def _nt_open(
        root: Any, name: str, access: int, disposition: int = 1, *, directory: bool = False,
        sharing: int = 7, security: int | None = None,
    ) -> Any:
        """Open ``name`` below the held object ``root``, or with no name that object again."""
        encoded = name.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(encoded + b"\0\0")
        unicode = _UnicodeString(len(encoded), len(encoded) + 2, ctypes.addressof(buffer))
        attributes = _ObjectAttributes(
            ctypes.sizeof(_ObjectAttributes), int(root), ctypes.pointer(unicode), 0x40, security,
            None,
        )
        result, io = ctypes.c_void_p(), _IOStatus()
        _status(_nt.NtCreateFile(
            ctypes.byref(result), access | 0x00100000, ctypes.byref(attributes), ctypes.byref(io),
            None, 0x80, sharing, disposition,
            0x00200000 | 0x20 | (1 if directory else 0), None, 0,
        ))
        return _types.HANDLE(result.value)

    def _descriptor(handle: Any, access: int) -> int:
        """A descriptor that owns ``handle``."""
        try:
            descriptor = msvcrt.open_osfhandle(
                int(handle), (os.O_RDWR if access & 0x40000000 else os.O_RDONLY)
                | os.O_BINARY | os.O_NOINHERIT,
            )
            handle.Detach()
            return descriptor
        finally:
            handle.Close()

    def _current_sid() -> Any:
        """Return this user's SID after making it the default owner of new objects.

        An elevated administrator token gives new objects the default owner
        BUILTIN\\Administrators, also the files that SQLite and HeavenBase create
        themselves (WAL, shared memory, artifacts). The process default owner is
        set to the user, as in a normal terminal, before this module creates or
        compares any owner (`own_new_files` does it at service start), so every
        new storage file stays owned by the user.
        """
        token = _security.OpenProcessToken(_api.GetCurrentProcess(), 0x0008)  # TOKEN_QUERY
        try:
            sid = _security.GetTokenInformation(token, 1)[0]  # TokenUser
            if _security.GetTokenInformation(token, 4) == sid:  # TokenOwner
                return sid
        finally:
            token.Close()
        try:
            # TOKEN_QUERY | TOKEN_ADJUST_DEFAULT; the user SID is always a valid owner.
            token = _security.OpenProcessToken(_api.GetCurrentProcess(), 0x0008 | 0x0080)
            try:
                _security.SetTokenInformation(token, 4, sid)
            finally:
                token.Close()
        except _types.error as error:
            raise WorkspaceUnsafe("elevated", NEW_FILES_NOT_OWNED) from error
        return sid

    def _opens_private(token: Any) -> bool:
        """Whether a process with ``token`` may open what is this user's alone.

        One in an AppContainer or with a restricted token may not: each file needs an entry for
        the sandbox as well. A low integrity level is no such limit: what the process makes
        takes its level.
        """
        sid, rights, label = _current_sid(), _security.ACL(), _security.ACL()
        rights.AddAccessAllowedAce(2, 0x001F01FF, sid)
        label.AddMandatoryAce(2, 0, 0x01, _security.ConvertStringSidToSid("S-1-16-4096"))
        descriptor = _security.SECURITY_DESCRIPTOR()
        descriptor.SetSecurityDescriptorOwner(sid, False)
        descriptor.SetSecurityDescriptorGroup(sid, False)
        descriptor.SetSecurityDescriptorDacl(True, rights, False)
        descriptor.SetSecurityDescriptorSacl(True, label, False)
        asked = _security.DuplicateTokenEx(token, 1, 0x0008, 2)  # To identify, TOKEN_QUERY.
        try:
            mapping = (ctypes.c_ulong * 4)(0x00120089, 0x00120116, 0x001200A0, 0x001F01FF)
            used, size = ctypes.create_string_buffer(256), ctypes.c_ulong(256)
            granted, allowed = ctypes.c_ulong(), ctypes.c_int()
            if not _access_check(bytes(descriptor), int(asked), 0x001F01FF, mapping, used,
                                 ctypes.byref(size), ctypes.byref(granted),
                                 ctypes.byref(allowed)):
                raise ctypes.WinError()
            return bool(allowed.value)
        finally:
            asked.Close()

    @cache
    def _in_a_sandbox() -> bool:
        token = _security.OpenProcessToken(  # TOKEN_QUERY | TOKEN_DUPLICATE
            _api.GetCurrentProcess(), 0x0008 | 0x0002)
        try:
            return not _opens_private(token)
        finally:
            token.Close()

    def _private_attributes(directory: bool = False, path: Path | None = None) -> Any:
        """The rights of what is made or closed here. What is only opened needs none: a sandbox
        may let a command read the token.

        Raises:
            WorkspaceUnsafe: ``sandboxed``, before anything is changed, when they would shut this
                process out, and with it the program that started it.
        """
        if _in_a_sandbox():
            raise _refused("sandboxed", path, directory=directory)
        sid = _current_sid()
        acl = _security.ACL()
        # FILE_ALL_ACCESS; directories propagate privacy to newly created children.
        acl.AddAccessAllowedAceEx(2, 0x03 if directory else 0, 0x001F01FF, sid)
        descriptor = _security.SECURITY_DESCRIPTOR()
        descriptor.SetSecurityDescriptorOwner(sid, False)
        descriptor.SetSecurityDescriptorDacl(True, acl, False)
        descriptor.SetSecurityDescriptorControl(0x1000, 0x1000)  # SE_DACL_PROTECTED
        attributes = _types.SECURITY_ATTRIBUTES()
        attributes.SECURITY_DESCRIPTOR = descriptor
        return attributes

    def _native_error(error: Any, path: Path) -> OSError:
        """The failure of a native call as Python raises it, with the file it is about."""
        return OSError(None, ctypes.FormatError(error.winerror).strip(), str(path), error.winerror)

    def _icacls(name: str, directory: bool, *, owner: bool = False) -> str:
        """What gives this user its rights to ``name``, and nobody loses any.

        It names the user by the SID: a name can lead to another account or to none. The entry
        that a folder hands down goes to folders only, so the files need the plain one too.
        """
        user = "*" + _security.ConvertSidToStringSid(_current_sid())
        own = f'`icacls {name} /setowner "{user}" /T /C` and then ' if owner else ""
        down = f' "{user}:(OI)(CI)F"' if directory else ""
        return (f"In a terminal opened as administrator run {own}`icacls {name} /grant "
                f'"{user}:F"{down} /T /C`, then start again')

    def _win_open(
        path: Path, access: int, disposition: int, *, directory: bool = False,
        private: bool = True,
    ) -> Any:
        try:
            return _file.CreateFile(
                str(path), access, 0x01 | 0x02,
                _private_attributes(directory, path) if private and disposition != 3 else None,
                disposition,  # 3 is OPEN_EXISTING.
                # OPEN_REPARSE_POINT prevents following links; BACKUP_SEMANTICS opens dirs.
                0x00200000 | (0x02000000 if directory else 0x80000000), None,
            )
        except _types.error as error:
            raise _native_error(error, path) from error

    def _keeps_rights(held: Any) -> bool:
        """Whether the volume stores access rights (FILE_PERSISTENT_ACLS); FAT and exFAT answer
        with invented ones and take every change without an error."""
        flags = ctypes.c_ulong()
        if not _kernel.GetVolumeInformationByHandleW(
                int(held), None, 0, None, None, ctypes.byref(flags), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(flags.value & 0x08)

    def _reason(
        held: Any, *, directory: bool = False, single_link: bool = True, partial: bool = False,
    ) -> UnsafeReason | None:
        """Why a held object is not this user's alone (`_access_reason`); None when it is.
        ``partial`` has no meaning here."""
        information = _file.GetFileInformationByHandle(held)
        attributes, links = information[0], information[7]
        if (attributes & 0x400 or bool(attributes & 0x10) != directory
                or (not directory and single_link and links != 1)):
            return "link"
        descriptor, text = _security.GetSecurityInfo(held, 1, 0x05), _security.ConvertSidToStringSid
        owner, acl = (descriptor.GetSecurityDescriptorOwner(),
                      descriptor.GetSecurityDescriptorDacl())
        reason = _access_reason(
            text(_current_sid()), "" if owner is None else text(owner),
            None if acl is None else [_entry(acl, index) for index in range(acl.GetAceCount())])
        if (reason == "other_owner" or acl is None) and not _keeps_rights(held):
            return "no_rights"
        return reason

    def _entry(acl: Any, index: int) -> tuple[int, int, int, str]:
        """Type, flags, mask and SID of one entry; type -1 for one with more to it, such as a
        condition or an object type."""
        try:
            (kind, flags), mask, sid = acl.GetAce(index)
            return kind, flags, mask, _security.ConvertSidToStringSid(sid)
        except (NotImplementedError, ValueError, _types.error):
            return -1, 0, 0, ""

    def _close(held: Any, *, directory: bool) -> None:
        """Give the rights of a held object, and of everything in a folder, to this user alone.

        What lies in the folder comes first: a run that is cut off finds the folder still open
        and closes everything again. What was made meanwhile took its rights from the open
        folder, so the folder is gone through once more. An entry of another owner, a link and a
        file with a second name keep their rights; whatever opens one refuses it.
        """
        if directory:
            with suppress(PermissionError):  # This user may not list it yet.
                _close_children(held)
        _set_private(held, directory)
        if directory:
            _close_children(held)

    def _set_private(held: Any, directory: bool) -> None:
        try:
            # READ_CONTROL | WRITE_DAC on the same object, whatever its name leads to now.
            writer = _nt_open(held, "", 0x00060000, directory=directory)
        except PermissionError as error:
            raise lacks_rights(directory=directory) from error
        try:
            _security.SetKernelObjectSecurity(  # The DACL, without what the parent hands down.
                writer, 0x80000004 - (1 << 32), _private_attributes(directory).SECURITY_DESCRIPTOR)
        except _types.error as error:
            raise _refused("no_rights", directory=directory) from error
        finally:
            writer.Close()

    def _close_children(held: Any) -> None:
        folder = _descriptor(_nt_open(held, "", 0x80020000, directory=True), 0x80020000)
        try:
            for name in list_directory(folder):
                try:
                    child = _open_at(folder, name, 0x00020080)
                except FileNotFoundError:
                    continue
                except PermissionError as error:
                    if name not in list_directory(folder):  # Deleted while it was still open.
                        continue
                    raise lacks_rights(directory=True) from error
                try:
                    handle = msvcrt.get_osfhandle(child)
                    directory = bool(_file.GetFileInformationByHandle(handle)[0] & 0x10)
                    reason = _reason(handle, directory=directory)
                    if reason in _CLOSABLE:
                        _set_private(handle, directory)
                    if directory and (reason is None or reason in _CLOSABLE):
                        _close_children(handle)
                finally:
                    os.close(child)
        finally:
            os.close(folder)
else:
    import fcntl

    def _chmod(name: str, directory: bool) -> str:
        return f"`chmod {700 if directory else 600} {name}`"

    def _reason(
        held: int | os.stat_result, *, directory: bool = False, single_link: bool = True,
        partial: bool = False,
    ) -> UnsafeReason | None:
        """Why an object is not this user's alone; None when it is.

        The set-group bit that a folder can take from its parent lets nobody in. ``partial``
        admits an object that lacks some of its owner's rights: SQLite gives its companions the
        rights of the moment.
        """
        metadata = held if isinstance(held, os.stat_result) else os.fstat(held)
        expected_type = stat.S_ISDIR if directory else stat.S_ISREG
        if not expected_type(metadata.st_mode) or (
                not directory and single_link and metadata.st_nlink != 1):
            return "link"
        if metadata.st_uid != os.geteuid():
            return "other_owner"
        own = 0o700 if directory else 0o600
        if not partial and metadata.st_mode & own != own:
            return "no_access"
        return "shared" if metadata.st_mode & 0o077 else None

    def _close(held: int, *, directory: bool) -> None:
        """Take every right of other accounts to a held object away.

        A folder without them closes everything in it, whatever rights that has. The bits of the
        group also bound every named entry of an access list.
        """
        try:
            os.fchmod(held, stat.S_IMODE(os.fstat(held).st_mode) & ~0o077)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
                raise _refused("no_rights", directory=directory) from error
            raise


def own_new_files() -> None:
    """Make this user the owner of every file this process creates from now on.

    Windows only: under an elevated administrator token the folders HeavenBase creates would
    otherwise belong to BUILTIN\\Administrators and give their rights to the owner, so the same
    user could not open them from a normal terminal. A POSIX file is always owned by the
    process's user.

    Raises:
        WorkspaceUnsafe: When the token refuses the change; the message tells the user to run
            from a normal, non-elevated terminal.
    """
    if os.name == "nt":
        _current_sid()


def _held(descriptor: int) -> Any:
    """What the native checks take of a descriptor."""
    return msvcrt.get_osfhandle(descriptor) if os.name == "nt" else descriptor


def _made_private(
    held: Any, path: Path, *, directory: bool, single_link: bool = True, partial: bool = False,
    retained: int | None = None,
) -> bool:
    """`close_to_others` for what the native checks take."""
    global _closings
    reason = _reason(held, directory=directory, single_link=single_link, partial=partial)
    if reason is None:
        return False
    if reason not in _CLOSABLE:
        raise _refused(reason, path, directory=directory)
    if directory and retained is not None:
        current = os.fstat(retained)
        if os.name != "nt" and os.stat("..", dir_fd=retained).st_dev != current.st_dev:
            raise _refused("shared", path, directory=True, protected=True)
        for protected in _protected_places(path):
            with suppress(FileNotFoundError):
                if os.path.samestat(current, storage_path(protected).stat()):
                    raise _refused("shared", path, directory=True, protected=True)
    try:
        _close(held, directory=directory)
    except WorkspaceUnsafe as error:
        raise _refused(error.reason, path, directory=directory) from error
    except OSError as error:
        raise OSError(error.errno, error.strerror, str(path)) from error
    reason = _reason(held, directory=directory, single_link=single_link, partial=partial)
    if reason is not None:  # The file system took the change and kept nothing of it.
        raise _refused("no_rights" if reason in _CLOSABLE else reason, path, directory=directory)
    _closings += 1
    return True


def _admit(held: Any, path: Path, *, directory: bool) -> None:
    """Require that what is held at ``path`` is this user's alone; one of QuoteMem's that others
    may open is closed to them first (`_require_ours`)."""
    reason = _reason(held, directory=directory)
    if reason is None:
        return
    if reason not in _CLOSABLE:
        raise _refused(reason, path, directory=directory)
    _require_ours(path, reason, directory=directory)
    # Windows opens without delete sharing. A POSIX name can move during the inventory.
    if os.name != "nt" and not os.path.samestat(os.fstat(held), path.lstat()):
        raise _refused("link", path, directory=directory)
    _made_private(held, path, directory=directory)


def validate_private_path(path: Path, *, directory: bool = False) -> None:
    """Require a regular file or folder that is this user's alone, and no link.

    One of QuoteMem's that other accounts may open is closed to them.

    Raises:
        WorkspaceUnsafe: It is not private and cannot be made so; the reason and the repair are
            named, and its rights are left as they are.
        OSError: It does not exist, or its rights cannot be read or written.
    """
    if os.name == "nt":
        try:
            handle = _win_open(path, 0x00020080, 3, directory=directory)
        except PermissionError as error:
            raise lacks_rights(path, directory=directory) from error
        try:
            _admit(handle, path, directory=directory)
        finally:
            handle.Close()
        return
    reason = _reason(path.lstat(), directory=directory)
    if reason is None:
        return
    if reason not in _CLOSABLE:
        raise _refused(reason, path, directory=directory)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                         | (os.O_DIRECTORY if directory else 0))
    try:
        _admit(descriptor, path, directory=directory)
    finally:
        os.close(descriptor)


def ensure_private_directory(path: Path) -> None:
    """Create one private directory, or require that an existing one is (`validate_private_path`).

    Raises:
        WorkspaceUnsafe: The folder there cannot hold memories.
        OSError: It cannot be created.
    """
    if os.name == "nt":
        try:
            _file.CreateDirectory(str(path), _private_attributes(True, path))
        except _types.error as error:
            if error.winerror != 183:  # ERROR_ALREADY_EXISTS
                raise _native_error(error, path) from error
    else:
        path.mkdir(mode=0o700, parents=False, exist_ok=True)
    validate_private_path(path, directory=True)


def open_private_file(path: Path, flags: int) -> int:
    """Open/create a private single-link file and return an owning binary fd.

    A file of QuoteMem's that other accounts may open is closed to them.
    """
    if os.name == "nt":
        access = 0x80000000 | 0x00020000
        if flags & (os.O_WRONLY | os.O_RDWR):
            access |= 0x40000000
        disposition = 1 if flags & os.O_EXCL else (4 if flags & os.O_CREAT else 3)
        handle = _win_open(path, access, disposition)
        try:
            descriptor = msvcrt.open_osfhandle(
                int(handle), (flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND))
                | os.O_BINARY | os.O_NOINHERIT,
            )
            handle.Detach()
        finally:
            handle.Close()
    else:
        descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        validate_private_file(descriptor, path)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def read_private(path: Path) -> bytes:
    """Read an owner-only regular file without following links."""
    with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
        return stream.read()


_SHARING_DELAYS: Final = (0.025, 0.05, 0.1, 0.2, 0.4)


def _windows_busy(error: OSError) -> bool:
    # Only Windows reports winerror. A POSIX permission denial is final.
    return getattr(error, "winerror", None) in (5, 32, 33)


def retry_sharing(
    operation: Callable[[], object], *, delays: tuple[float, ...] = _SHARING_DELAYS,
) -> None:
    """Give a Windows reader or scanner time to release a handle."""
    for delay in delays:
        try:
            operation()
            return
        except OSError as error:
            if not _windows_busy(error):
                raise
            time.sleep(delay)
    operation()


def retry_store_file(operation: Callable[[], None]) -> None:
    """Retry a single store rename or deletion for about three seconds."""
    try:
        retry_sharing(operation, delays=(*_SHARING_DELAYS, 0.8, 1.6))
    except OSError as error:
        if not _windows_busy(error):
            raise
        raise QuoteMemError(
            "store_file_busy", "Windows refused access to a store file. Try again shortly."
        ) from None


class NotFlushed(OSError):
    """A file holds its new bytes, but its folder could not be flushed: every reader finds
    them, and only a power cut could still bring the old ones back."""


def replace_private(path: Path, data: bytes) -> None:
    """Replace a private file whole: after a crash it holds the old bytes or the new ones.

    The unfinished copy has one name, so a crash leaves at most one and the next write takes
    it away. One writer at a time in this process; the data folder's owner excludes others.

    Raises:
        NotFlushed: The new bytes are in place. After any other error the old ones are.
    """
    stage = path.with_name(path.name + ".tmp")
    with _REPLACING:
        stage.unlink(missing_ok=True)
        try:
            with os.fdopen(open_private_file(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL),
                           "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stage, path)
        except BaseException:
            stage.unlink(missing_ok=True)
            raise
        try:
            sync_directory(path.parent)
        except (OSError, QuoteMemError) as error:
            raise NotFlushed(f"{path.name}: its folder could not be flushed") from error


def validate_private_file(descriptor: int, path: Path) -> None:
    """Revalidate a retained private file's ACL/mode, links and no-follow identity.

    The caller owns the descriptor throughout validation. The rights are read from the held
    file; a pathname alone cannot establish the identity of a previously opened file.
    """
    _admit(_held(descriptor), path, directory=False)
    metadata, located = os.fstat(descriptor), path.lstat()
    if not stat.S_ISREG(located.st_mode) or (
        metadata.st_dev, metadata.st_ino
    ) != (located.st_dev, located.st_ino):
        raise _refused("link", path)


def open_regular_file(path: Path, flags: int) -> int:
    """Open public data without following links; return an owning binary descriptor.

    Existing ACLs/modes are preserved. Files must be regular, singly linked and
    match the final pathname's identity. Creation is exclusive when requested;
    append uses the native descriptor flag. Truncation is deliberately unsupported
    so admission never destroys bytes before identity validation.
    """
    if flags & os.O_TRUNC:
        raise ValueError("Regular-file admission cannot truncate existing data")
    if os.name == "nt":
        access = 0x80000000
        if flags & (os.O_WRONLY | os.O_RDWR):
            access |= 0x40000000
        disposition = 1 if flags & os.O_CREAT and flags & os.O_EXCL else (
            4 if flags & os.O_CREAT else 3
        )
        handle = _win_open(path, access, disposition, private=False)
        try:
            information = _file.GetFileInformationByHandle(handle)
            if information[0] & (0x400 | 0x10) or information[7] != 1:
                raise OSError(errno.EINVAL, "Expected a singly linked regular file", str(path))
            descriptor = msvcrt.open_osfhandle(
                int(handle), (flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND))
                | os.O_BINARY | os.O_NOINHERIT,
            )
            handle.Detach()
        finally:
            handle.Close()
    else:
        descriptor = os.open(
            path, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600,
        )
    try:
        held, located = os.fstat(descriptor), path.lstat()
        if (
            not stat.S_ISREG(held.st_mode) or held.st_nlink != 1
            or not stat.S_ISREG(located.st_mode)
            or (held.st_dev, held.st_ino) != (located.st_dev, located.st_ino)
        ):
            raise OSError(errno.EINVAL, "Regular file identity changed", str(path))
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def lock_exclusive(descriptor: int) -> None:
    """Acquire a real nonblocking process lock, released when the descriptor closes.

    Raises BlockingIOError on contention; other native errors remain failures.
    Windows locks byte zero even for empty files; POSIX uses an exclusive flock.
    """
    if os.name == "nt":
        try:
            _file.LockFileEx(msvcrt.get_osfhandle(descriptor), 0x03, 1, 0, _types.OVERLAPPED())
        except _types.error as error:
            if error.winerror == 33:  # ERROR_LOCK_VIOLATION
                raise BlockingIOError(errno.EAGAIN, "Another process owns this file") from error
            raise ctypes.WinError(error.winerror) from error
    else:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock_file(descriptor: int) -> None:
    """Release exactly the native lock acquired by lock_exclusive."""
    if os.name == "nt":
        try:
            _file.UnlockFileEx(msvcrt.get_osfhandle(descriptor), 1, 0, _types.OVERLAPPED())
        except _types.error as error:
            raise ctypes.WinError(error.winerror) from error
    else:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


def open_directory(path: Path, *, private: bool = True) -> int:
    """Retain a no-follow directory descriptor supporting real metadata flushes."""
    if os.name == "nt":
        try:
            handle = _file.CreateFile(str(path), 0xC0020000, 7, None, 3, 0x02200000, None)
        except _types.error as error:
            raise _native_error(error, path) from error
        try:
            attributes = _file.GetFileInformationByHandle(handle)[0]
            reason = _reason(handle, directory=True) if private else (
                "link" if attributes & 0x400 or not attributes & 0x10 else None)
            if reason is not None:
                raise _refused(reason, path, directory=True)
            descriptor = msvcrt.open_osfhandle(
                int(handle), os.O_RDWR | os.O_BINARY | os.O_NOINHERIT,
            )
            handle.Detach()
            return descriptor
        finally:
            handle.Close()
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def open_file_at(parent: int, name: str, flags: int, *, directory: bool = False) -> int:
    """Open one entry relative to a retained directory, including on Windows.

    Windows uses NtCreateFile RootDirectory, never a reconstructed pathname.
    The returned descriptor owns the native handle. Callers validate its identity
    and ACL before using it; no reparse target is followed or existing file truncated.
    """
    if os.name == "nt":
        if flags & os.O_TRUNC:
            raise ValueError("Anchored admission cannot truncate existing files")
        access = 0x80020000
        if directory or flags & (os.O_WRONLY | os.O_RDWR):
            access |= 0x40000000
        disposition = 2 if flags & os.O_CREAT and flags & os.O_EXCL else (
            3 if flags & os.O_CREAT else 1
        )
        return _open_at(parent, name, access, disposition, directory=directory)
    return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                   | (os.O_DIRECTORY if directory else 0),
                   0o700 if directory else 0o600, dir_fd=parent)


def stat_at(parent: int, name: str) -> os.stat_result:
    """Read one anchored entry's identity without following a redirected target."""
    if os.name != "nt":
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    descriptor = _open_at(parent, name, 0x00020080)
    try:
        return os.fstat(descriptor)
    finally:
        os.close(descriptor)


def validate_private_descriptor(
    descriptor: int, *, directory: bool = False, single_link: bool = True,
) -> None:
    """Check that a retained object is this user's alone, without changing it.

    Args:
        descriptor: Borrowed no-follow handle.
        directory: Require a directory rather than a regular file.
        single_link: Require one link for file admission.

    Raises:
        WorkspaceUnsafe: Owner, rights, type, reparse or link validation failed.
        OSError: The retained descriptor could not be queried.
    """
    reason = _reason(_held(descriptor), directory=directory, single_link=single_link)
    if reason is not None:
        raise _refused(reason, directory=directory)


def close_to_others(
    descriptor: int, path: Path, *, directory: bool = False, single_link: bool = True,
    partial: bool = False,
) -> bool:
    """Require that a retained object of QuoteMem's is this user's alone, closing it to others.

    Args:
        descriptor: Borrowed no-follow handle of an object that is known to be QuoteMem's.
        path: Its place, for the disk root and the words of a refusal.
        directory: Require a directory rather than a regular file.
        single_link: Require one link for file admission.
        partial: Admit a file that lacks some of its owner's rights (POSIX).

    Returns:
        Whether others had been able to open it.

    Raises:
        WorkspaceUnsafe: It is not, and closing it does not make it so.
        OSError: Its rights could not be read or written.
    """
    return _made_private(_held(descriptor), path, directory=directory, single_link=single_link,
                         partial=partial, retained=descriptor)


def lacks_rights(path: Path | None = None, *, directory: bool = False) -> WorkspaceUnsafe:
    """The refusal of a file or folder of QuoteMem's that the system does not let this user open.
    In a sandbox no new right of the user helps."""
    return _refused("sandboxed" if os.name == "nt" and _in_a_sandbox() else "no_access", path,
                    directory=directory)


def sync_descriptor(descriptor: int) -> None:
    """Flush a retained write-capable file/directory handle; propagate every failure."""
    if os.name == "nt":
        try:
            _file.FlushFileBuffers(msvcrt.get_osfhandle(descriptor))
        except _types.error as error:
            raise ctypes.WinError(error.winerror) from error
    else:
        os.fsync(descriptor)


def list_directory(parent: int) -> list[str]:
    """Enumerate a retained directory itself, independent of its current pathname."""
    if os.name != "nt":
        return os.listdir(parent)
    result: list[str] = []
    restart = True
    while True:
        buffer, io = ctypes.create_string_buffer(65536), _IOStatus()
        status = _nt.NtQueryDirectoryFile(
            msvcrt.get_osfhandle(parent), None, None, None, ctypes.byref(io), buffer,
            len(buffer), 12, False, None, restart,  # FileNamesInformation
        )
        restart = False
        if status & 0xFFFFFFFF == 0x80000006:  # STATUS_NO_MORE_FILES
            return result
        _status(status)
        offset = 0
        while True:
            following, _, length = struct.unpack_from("<III", buffer, offset)
            name = buffer.raw[offset + 12:offset + 12 + length].decode("utf-16-le")
            if name not in {".", ".."}:
                result.append(name)
            if not following:
                break
            offset += following


def _unlink_at(
    parent: int, name: str, expected: tuple[int, int], *, directory: bool = False,
    allow_readonly: bool = False,
    expected_links: int = 1,
) -> None:
    """Delete the exact opened entry beneath an anchor; never a replacement path.

    Windows POSIX disposition unlinks even while a validation handle is retained.
    Readonly immutable copies may be removed only by a terminal purge caller.
    """
    if os.name != "nt":
        value = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (value.st_dev, value.st_ino) != expected:
            raise _refused("link", directory=directory)
        if not directory and value.st_nlink != expected_links:
            raise _refused("link", directory=directory)
        os.rmdir(name, dir_fd=parent) if directory else os.unlink(name, dir_fd=parent)
        return
    # Omit FILE_SHARE_DELETE to exclude competing delete/rename handles. NTFS
    # hardlinks bypass sharing; require both pre- and post-unlink link counts.
    descriptor = _open_at(parent, name, 0x00030080, directory=directory, sharing=3)
    try:
        value = os.fstat(descriptor)
        if (value.st_dev, value.st_ino) != expected:
            raise _refused("link", directory=directory)
        if not directory and value.st_nlink != expected_links:
            raise _refused("link", directory=directory)
        validate_private_descriptor(descriptor, directory=directory,
                                    single_link=expected_links == 1)
        flags = ctypes.c_ulong(0x03 | (0x10 if allow_readonly else 0))
        if not _kernel.SetFileInformationByHandle(
            msvcrt.get_osfhandle(descriptor), 21, ctypes.byref(flags), ctypes.sizeof(flags),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not directory and os.fstat(descriptor).st_nlink != expected_links - 1:
            # A link created after the first check must never produce successful
            # purge evidence. Namespace removal may already be partial.
            raise _refused("link", directory=directory)
    finally:
        os.close(descriptor)


def unlink_at(
    parent: int, name: str, expected: tuple[int, int], *, directory: bool = False,
    allow_readonly: bool = False,
) -> None:
    """Remove an identity-checked entry; terminal files must have exactly one link.

    Args:
        parent: Borrowed retained no-follow directory descriptor.
        name: One entry beneath that descriptor.
        expected: Required device and inode of the deletion handle.
        directory: Require a directory rather than a regular file.
        allow_readonly: Permit terminal removal of immutable artifact copies.

    Returns:
        None: The namespace operation completed; caller must sync the parent.

    Raises:
        QuoteMemError: Identity, link count, type or ACL changed.
        OSError: Native deletion or exclusive sharing failed.
    """
    _unlink_at(parent, name, expected, directory=directory, allow_readonly=allow_readonly)


def unlink_probe_at(parent: int, name: str, expected: tuple[int, int], links: int) -> None:
    """Remove only an explicitly counted one/two-link capability probe entry.

    Args:
        parent: Borrowed probe directory descriptor.
        name: Verified probe basename.
        expected: Exact probe device/inode.
        links: Exact observed link count, restricted to one or two.

    Returns:
        None: Probe entry removed; this function is never a terminal purge API.

    Raises:
        ValueError: The probe supplied another link count.
        QuoteMemError: The deletion handle no longer matches the probe evidence.
        OSError: Native deletion or sharing failed.
    """
    if type(links) is not int or links not in {1, 2}:
        raise ValueError("Probe cleanup requires one or two verified links")
    _unlink_at(parent, name, expected, expected_links=links)


def link_at(parent: int, source: str, target: str) -> None:
    """Create an exclusive hardlink between entries anchored to one directory."""
    if os.name != "nt":
        os.link(source, target, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        return
    if not target or target in {".", ".."} or any(c in target for c in "/\\:\x00"):
        raise ValueError("Anchored link requires one ordinary basename")
    descriptor = _open_at(parent, source, 0x00030080)
    try:
        class LinkInfo(ctypes.Structure):
            _fields_ = [("ReplaceIfExists", ctypes.c_ubyte), ("RootDirectory", ctypes.c_void_p),
                        ("FileNameLength", ctypes.c_ulong), ("FileName", ctypes.c_wchar * 1)]

        encoded = target.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(
            max(ctypes.sizeof(LinkInfo), LinkInfo.FileName.offset + len(encoded)),
        )
        info = LinkInfo.from_buffer(buffer)
        info.ReplaceIfExists = False
        info.RootDirectory = msvcrt.get_osfhandle(parent)
        info.FileNameLength = len(encoded)
        ctypes.memmove(ctypes.addressof(buffer) + LinkInfo.FileName.offset, encoded, len(encoded))
        io = _IOStatus()
        _status(_nt.NtSetInformationFile(
            msvcrt.get_osfhandle(descriptor), ctypes.byref(io), buffer, len(buffer), 11,
        ))
    finally:
        os.close(descriptor)


def sync_directory(path: Path) -> None:
    """Flush a real no-follow directory handle and propagate unsupported operation."""
    if os.name == "nt":
        descriptor = open_directory(path, private=False)
        try:
            sync_descriptor(descriptor)
        finally:
            os.close(descriptor)
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def exclusive_owner(root: Path) -> Iterator[None]:
    """Hold a real nonblocking process lock before either HB database is opened."""
    ensure_private_directory(root)
    directory: Any = None
    descriptor = -1
    locked, failed, pid = False, True, os.getpid()
    try:
        if os.name == "nt":
            directory = _win_open(root, 0x00020080, 3, directory=True)
            _admit(directory, root, directory=True)
            descriptor = open_private_file(root / OWNER_LOCK_NAME, os.O_CREAT | os.O_RDWR)
            try:
                lock_exclusive(descriptor)
            except BlockingIOError as error:
                raise QuoteMemError("workspace_locked", STORE_IN_USE) from error
            locked = True
        else:
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                descriptor = os.open(
                    OWNER_LOCK_NAME, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600, dir_fd=directory,
                )
            except PermissionError as error:
                raise lacks_rights(root / OWNER_LOCK_NAME) from error
            _admit(descriptor, root / OWNER_LOCK_NAME, directory=False)
            metadata = os.fstat(descriptor)
            located = os.stat(OWNER_LOCK_NAME, dir_fd=directory, follow_symlinks=False)
            if (metadata.st_dev, metadata.st_ino) != (located.st_dev, located.st_ino):
                raise _refused("link", root / OWNER_LOCK_NAME)
            try:
                lock_exclusive(descriptor)
            except BlockingIOError as error:
                raise QuoteMemError("workspace_locked", STORE_IN_USE) from error
            locked = True
            os.fsync(directory)
        yield
        failed = False
    finally:
        try:
            if descriptor >= 0:
                try:
                    # Windows may release a closed handle's lock only some time later.
                    # A fork child never unlocks its parent's lock (as WorkspaceOwner.close).
                    if locked and os.getpid() == pid:
                        unlock_file(descriptor)
                except OSError:
                    if not failed:  # Never in place of the body's own exception.
                        raise
                finally:
                    os.close(descriptor)
        finally:
            if directory is not None:
                directory.Close() if os.name == "nt" else os.close(directory)
