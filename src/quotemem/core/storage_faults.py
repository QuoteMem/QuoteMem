"""A disk that fails: its two codes, and how one is told from every other failure; and what a
person is told of a damaged database file.

A full, read-only, busy or failing disk harms no stored row, because each transaction of the
store is whole. The driver's own error passes through the service, and the caller is told the
fault's code (``adapters.http.errors``), never that error: it names stored content. The read
model asks the store what is there (``StoreReadModel.settle``) and interrupted work is
tried again at its own pace, so the service goes on by itself once the disk works again. Data
that is damaged, a database file that was moved and a changed owner are no such fault:
nothing the store then says can be trusted.
"""

import errno
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

from quotemem.core.errors import QuoteMemError, StoreClosed
from quotemem.core.platform_files import in_shell, local_path

_CHAIN_LIMIT = 8
"""Causes followed from a wrapper to the driver's or the system's own error."""

StorageFault = Literal["storage_full", "storage_failed"]
"""A disk without room, and a disk or file system that refuses for another reason."""

STORAGE_CODES: Final[frozenset[StorageFault]] = frozenset({"storage_full", "storage_failed"})
"""The codes that a caller is told for a disk's fault."""

_SAYS: Final[Mapping[StorageFault, str]] = {
    "storage_full": "The disk is full. Nothing stored is lost. Free some space, then ",
    "storage_failed": "The disk cannot be read or written. Nothing stored is lost. Repair it, "
                      "then "}

_FULL_CODES = frozenset({sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR_SHMSIZE})
"""SQLite's codes of a disk without room. It answers the second one, of the family of errors
that read or write, when the file that WAL connections share cannot be made longer."""
_FAILED_CODES = frozenset({
    sqlite3.SQLITE_PERM, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY,
    sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PROTOCOL,
})
"""SQLite's primary result codes of a transaction the disk or another program refused."""

_DAMAGE_CODES = frozenset({
    sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, 522, 1032, 8202, 8458,
})
"""The primary codes of a damaged database, and the extended codes of the families above that
name damage: a file is shorter than what was written to it (SQLITE_IOERR_SHORT_READ; a disk
that refuses to read answers SQLITE_IOERR_READ), the open database file was moved or deleted
(SQLITE_READONLY_DBMOVED), a page's checksum differs (SQLITE_IOERR_DATA), the file system is
corrupt (SQLITE_IOERR_CORRUPTFS)."""

_FULL_ERRNOS = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})
_FAILED_ERRNOS = frozenset({errno.EIO, errno.EROFS, errno.EBUSY})


def own_error(error: BaseException) -> BaseException | None:
    """The driver's, the system's or a refusal's own error behind its wrappers, if one is there."""
    current: BaseException | None = error
    for _ in range(_CHAIN_LIMIT):
        if current is None or isinstance(current, sqlite3.Error | OSError) or (
            isinstance(current, QuoteMemError) and current.code in STORAGE_CODES
        ):
            return current
        driver = getattr(current, "orig", None)  # SQLAlchemy's wrapper names it there.
        current = driver if isinstance(driver, BaseException) else current.__cause__ or (
            None if current.__suppress_context__ else current.__context__)
    return None


def names_damage(database: int | None) -> bool:
    """Whether a SQLite result code names damaged data."""
    return database is not None and not {database, database & 0xFF}.isdisjoint(_DAMAGE_CODES)


def is_damage(error: BaseException) -> bool:
    """Whether a failure says that the stored data is damaged or its file is another one now."""
    return names_damage(getattr(own_error(error), "sqlite_errorcode", None))


UNREADABLE: Final = "SQLite cannot read it"
"""What is found in a database file whose pages SQLite cannot follow, and in one that is none."""

Remedy = Literal["compact", "rebuild"]
"""The command that helps a person who has no sound copy of a damaged store."""


def damage_in(connection: sqlite3.Connection) -> str | None:
    """What SQLite's check of the whole open file finds first, or None for a sound one."""
    try:
        [(found,)] = connection.execute("PRAGMA integrity_check(1)")
    except sqlite3.DatabaseError as error:
        if not is_damage(error):
            raise
        return UNREADABLE
    return None if found == "ok" else found


def damaged(database: Path, found: str, remedy: Remedy | None = None) -> QuoteMemError:
    """The refusal of a damaged database file, with what a person can do about it.

    Args:
        database: The original database, even when checking a copy.
        found: What is damaged, in SQLite's words or `UNREADABLE`; never a stored value.
        remedy: The command that helps without a sound copy, if one does.
    """
    message = (f"{database.name} is damaged ({found}). Put a sound copy of the data folder "
               "in its place")
    if remedy is not None:
        workspace = local_path(database).absolute().parent
        folder = in_shell(workspace.parent) if workspace.name == "workspace" else "<this data dir>"
        if remedy == "compact":
            message += (". Without one, copy the folder first. SQLite cannot always tell a "
                        "damaged row from a damaged index. "
                        f"`quotemem compact --data-dir {folder}` rebuilds indexes from the rows "
                        "but cannot mend a row")
        else:
            message += (f". Without one, `quotemem rebuild --from {folder} --to <new data dir>` "
                        "stores the messages that can still be read")
    return QuoteMemError("parity_mismatch", message)


def fault_of_numbers(system: int | None, database: int | None) -> StorageFault | None:
    """The disk's fault that an ``errno`` or, if there is one, SQLite's result code names."""
    if names_damage(database):
        return None
    codes, full, failed = ({system}, _FULL_ERRNOS, _FAILED_ERRNOS) if database is None else (
        {database, database & 0xFF}, _FULL_CODES, _FAILED_CODES)
    return "storage_full" if codes & full else "storage_failed" if codes & failed else None


def storage_fault(error: BaseException) -> StorageFault | None:
    """The code of a failure that is only the disk's: nothing stored is harmed by it.

    Follows the causes from a wrapper to the driver's or the system's own error. A
    chain that names damage, a constraint or a program's defect is no such fault.

    Args:
        error: The raised exception.

    Returns:
        ``storage_full``, ``storage_failed`` or None for every other failure.
    """
    origin = own_error(error)
    if isinstance(origin, QuoteMemError):
        return "storage_full" if origin.code == "storage_full" else "storage_failed"
    return fault_of_numbers(
        getattr(origin, "errno", None), getattr(origin, "sqlite_errorcode", None))


def say_fault(fault: StorageFault, then: str) -> str:
    """What a program that the disk ended tells a person: ``then`` names what to do again."""
    return f"{_SAYS[fault]}{then}."


def refused_for_now(error: BaseException) -> bool:
    """Whether nothing failed: the read view is being rebuilt, the photos wait for a forget (a
    cause behind that code is a failure), or the store opens or closes."""
    code = getattr(error, "code", None)
    return isinstance(error, StoreClosed) or code == "index_rebuilding" or (
        code == "photos_settling" and error.__cause__ is None)


def is_passing(error: BaseException) -> bool:
    """Whether a failure passes without anybody's repair, so its work is tried again later:
    a disk's fault, or a refusal for now."""
    return storage_fault(error) is not None or refused_for_now(error)
