"""The user QuoteMem stores under: one person on one computer is one user, and only a dataset
(`DATASET`) is another.

The plugins (``integrations/core/config.mjs`` ``resolveUser``) store under ``QUOTEMEM_USER_ID``,
else the name ``quotemem setup`` saved in the plugins' settings file (``QUOTEMEM_ENV_FILE``, else
``~/.quotemem/env``), else the OS account name, else ``default``, cut to ``MAX_USER_ID_CHARS``.
``quotemem memories`` lists the user by the same rule. ``quotemem serve`` takes its default user
from ``QUOTEMEM_USER_ID`` (setup saves it in ``~/.quotemem/service.env`` too, and the plugins
start the service with it), else the OS account name, else ``default``: so the service, the
console and every agent name the same user.

The account name is the one Node.js ``os.userInfo()`` reports: on POSIX the passwd entry of the
effective user id, on Windows ``GetUserNameW``. Neither reads ``USER``, ``LOGNAME`` or
``USERNAME``, which a service started by the tray, a login item or a plugin may lack or inherit
from another account.
"""

from __future__ import annotations

import codecs
import hashlib
import hmac
import json
import os
import sys
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from quotemem.core.errors import QuoteMemError
from quotemem.core.settings_table import FILE_VARIABLE, start_value
from quotemem.core.tool_names import after_reserved, like_reserved, unseen

if TYPE_CHECKING:
    from quotemem.store.offline import ExistingStore
    from quotemem.store.writer import Writer

MAX_USER_ID_CHARS: Final = 1024
"""The longest user id: the plugins' ``MAX_ID_CHARS`` and the API's limit."""

FALLBACK_USER_ID: Final = "default"
"""The user when neither ``QUOTEMEM_USER_ID`` nor an account name is found."""

MAX_SETTINGS_BYTES: Final = 64 * 1024
"""The largest plugins' settings file read, as the plugins read it (``hooks/env.mjs``)."""

_UNLEN: Final = 256
"""The longest Windows account name (``UNLEN``), without its terminating zero."""


def windows_account_name(advapi32: Any) -> str | None:
    """The account name ``GetUserNameW`` of ``advapi32`` reports for this process, else None."""
    import ctypes
    from ctypes import wintypes

    size = wintypes.DWORD(_UNLEN + 1)
    buffer = ctypes.create_unicode_buffer(size.value)
    if not advapi32.GetUserNameW(buffer, ctypes.byref(size)):
        return None
    return buffer.value or None


if sys.platform == "win32":

    def _account_name() -> str | None:
        import ctypes

        return windows_account_name(ctypes.WinDLL("advapi32", use_last_error=True))

else:

    def _account_name() -> str | None:
        import pwd

        try:
            return pwd.getpwuid(os.geteuid()).pw_name
        except KeyError:
            return None


def os_user_name(account: Callable[[], str | None] | None = None) -> str | None:
    """The OS account name, as the plugins' ``osUser`` finds it: None when it cannot be read,
    is empty or is longer than ``MAX_USER_ID_CHARS``."""
    try:
        name = (account or _account_name)()
    except OSError:
        return None
    return name if name and len(name) <= MAX_USER_ID_CHARS else None


def default_user_id(environment: Mapping[str, str],
                    account: Callable[[], str | None] | None = None) -> str:
    """``QUOTEMEM_USER_ID``, else the OS account name, else ``default``, cut to
    ``MAX_USER_ID_CHARS``: the user the plugins store under."""
    user = start_value("user_id", environment) or os_user_name(account) or FALLBACK_USER_ID
    return user[:MAX_USER_ID_CHARS]


def plugin_settings_file(environment: Mapping[str, str]) -> Path:
    """The plugins' settings file: ``QUOTEMEM_ENV_FILE``, else ``~/.quotemem/env``."""
    named = environment.get("QUOTEMEM_ENV_FILE")
    return Path(named) if named else Path.home() / ".quotemem" / "env"


def saved_user_id(path: Path) -> str | None:
    """``QUOTEMEM_USER_ID`` of a ``NAME=value`` settings file, read as the plugins read it
    (a byte order mark names its encoding; ``export``, comments and one pair of quotes
    allowed), else None.

    Raises:
        QuoteMemError: ``schema_invalid`` for a name that is not UTF-8, with the file.
    """
    try:
        if not path.is_file() or path.stat().st_size > MAX_SETTINGS_BYTES:
            return None
        held = path.read_bytes()
    except OSError:
        return None
    wide = held.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    text = held.decode("utf-16" if wide else "utf-8-sig", "replace")
    if "\0" in text:
        return None
    found: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("export ") or line.startswith("export\t"):
            line = line[7:].lstrip()
        name, equals, value = line.partition("=")
        if not equals or line.startswith("#") or name.strip() != "QUOTEMEM_USER_ID":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        found = value
    if not found:
        return None
    start_value("user_id", {  # refuses a name that is not UTF-8, with its file
        "QUOTEMEM_USER_ID": found,
        FILE_VARIABLE: json.dumps({"path": str(path), "names": ["QUOTEMEM_USER_ID"]})})
    return found


def plugin_user_id(environment: Mapping[str, str],
                   account: Callable[[], str | None] | None = None) -> str:
    """The user the plugins store under: ``QUOTEMEM_USER_ID``, else the name saved in the
    plugins' settings file, else the OS account name, else ``default``."""
    user = (start_value("user_id", environment)
            or saved_user_id(plugin_settings_file(environment))
            or os_user_name(account) or FALLBACK_USER_ID)
    return user[:MAX_USER_ID_CHARS]


DATASET: Final = "dataset:"
"""How the name of a dataset begins: a store of memories the person asked for by name, such as
the chats of another program. It is a user of its own; no app gives the person such a name."""


def dataset_name(name: str) -> str | None:
    """What a user's name calls a dataset, without `DATASET`; None for a name of the person's.
    `DATASET` counts however it is written (`after_reserved`), so that a slip of the keyboard
    never puts a dataset's conversations among the person's."""
    called = after_reserved(name, DATASET.removesuffix(":"), limit=MAX_USER_ID_CHARS)
    return None if called is None else called.strip()


def check_name(name: str) -> None:
    """Refuse a user's name that only looks like a dataset's (`like_reserved`). Read as the
    person's, as every other name on a one-user service, it would show his memories and put
    the dataset's among them; read as a dataset's, it could join two users. Refuse also `DATASET`
    with nothing to see behind it: no list could show which dataset that is.

    Raises:
        QuoteMemError: ``invalid_request``.
    """
    called = dataset_name(name)
    if called is not None and all(letter.isspace() or unseen(letter)
                                  or unicodedata.category(letter) == "Cc" for letter in called):
        raise QuoteMemError(
            "invalid_request", f"user_id names a dataset without its name. Type it after {DATASET}")
    if like_reserved(name, DATASET.removesuffix(":"), limit=MAX_USER_ID_CHARS):
        raise QuoteMemError(
            "invalid_request",
            f"user_id looks like the name of a dataset, but the word before it has a letter of "
            f"another alphabet or another colon. Type {DATASET} again")


def user_of(name: str | None, main: str | None, default: str) -> str:
    """The user a name means. On a one-user service (``main``) a dataset is itself, in the one
    spelling of its name, so an unknown one is empty and never shows the person's memories; every
    other name is the main user, as apps give one person different names. Elsewhere it is the
    user of that name, and ``default`` when none is named."""
    if main and name and (dataset := dataset_name(name)) is not None:
        return DATASET + dataset
    return main or name or default


_MAIN_SCOPE: Final = "main-scope"
"""The last one-user service's scope, bound to its own Writer lease."""


def _scope_record(scope: str, lease: object, bind: Callable[[str, object], str]) -> bytes:
    proof = bind("main-scope", [scope, lease])
    return f"{scope} {proof}".encode("ascii")


def record_main_scope(writer: Writer, main: str | None) -> None:
    """Record the one-user rule for a stopped listing while the service owns the store."""
    from quotemem.core import service_log
    from quotemem.core.identity import scope_id
    from quotemem.core.platform_files import replace_private

    path = writer.runtime.root / _MAIN_SCOPE
    try:
        if main is None:
            path.unlink(missing_ok=True)
        else:
            lease = writer.get_control("lease:writer")
            if lease is not None:
                owner = lease["value"]["owner_instance_id"]
                replace_private(path, _scope_record(scope_id("user", main), owner,
                                                    writer.bind_content))
    except (OSError, QuoteMemError) as error:
        # A previous Writer's record cannot count even if it could not be removed.
        service_log.fault(service_log.Place.DATA_FOLDER, error)


def offline_user(store: ExistingStore, bind: Callable[[str, object], str], name: str) -> str | None:
    """Resolve an exact name or a proven alias. None means neither could be verified."""
    from quotemem.cloud.snapshot import user_of as registered
    from quotemem.core.identity import scope_id
    from quotemem.core.platform_files import open_regular_file, validate_private_descriptor

    if store.get_control(f"scope:{scope_id('user', name)}") is not None:
        return name
    try:
        descriptor = open_regular_file(store.root / _MAIN_SCOPE, os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as file:
            validate_private_descriptor(descriptor)
            record = file.read(128)
        scope = record.partition(b" ")[0].decode("ascii")
    except (OSError, QuoteMemError, UnicodeError):
        return None
    lease = store.get_control("lease:writer")
    if lease is None or not hmac.compare_digest(
            record, _scope_record(scope, lease["value"]["owner_instance_id"], bind)):
        return None
    check_name(name)
    main = registered(store, scope)
    if main is not None and scope_id("user", main) != scope:
        raise QuoteMemError("binding_mismatch", "The main user differs from its registered scope")
    # A dataset may have been filled before the main user saved anything.
    return user_of(name, main or name, name)


def check_main_user(name: str, where: str = "QUOTEMEM_USER_ID (or --user-id)") -> None:
    """Refuse a dataset as the user of the requests that name none: every app's memories would
    go into it. ``where`` says where the name stands.

    Raises:
        QuoteMemError: ``schema_invalid``.
    """
    if dataset_name(name) is not None:
        raise QuoteMemError(
            "schema_invalid",
            f"{where} names a dataset ({DATASET}...). The service "
            "needs the name of the person every app saves for; give a dataset's name in the "
            "requests that mean it, or to one agent once `quotemem setup` has saved the "
            "person's name")


MAIN_USER_FILE: Final = "main-user"
"""Where a service with no configured user keeps the main user it chose at its first start."""


def saved_main_user(data_dir: Path) -> str | None:
    """The main user the first start of a service with no configured user kept in ``data_dir``;
    None where none did.

    Raises:
        QuoteMemError: ``workspace_unsafe`` for a file that is not this user's private file;
            ``schema_invalid`` when the kept name is a dataset's (`check_main_user`).
        OSError: When the file cannot be read.
    """
    from quotemem.core.platform_files import open_private_file

    try:
        descriptor = open_private_file(data_dir / MAIN_USER_FILE, os.O_RDONLY)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as kept:
        text = kept.read(4 * MAX_USER_ID_CHARS + 1).decode("utf-8", "replace").strip()
    if text:
        check_main_user(text, f"The file {MAIN_USER_FILE} in the data folder")
    return text[:MAX_USER_ID_CHARS] or None


def kept_main_user(data_dir: Path, candidate: str) -> str:
    """The main user of a service with no configured user: `saved_main_user`, else
    ``candidate``, which is kept now (mode 0600).

    Raises:
        QuoteMemError: As `saved_main_user`.
        OSError: When the file cannot be read or written.
    """
    from quotemem.core.platform_files import open_private_file

    if (saved := saved_main_user(data_dir)) is not None:
        return saved
    descriptor = open_private_file(data_dir / MAIN_USER_FILE,
                                   os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    with os.fdopen(descriptor, "wb") as kept:
        kept.write(candidate.encode("utf-8"))
    return candidate


def remove_plugin_forgets(user_id: str, port: int) -> None:
    """Remove local replay files for one deleted user on this service's port."""
    from quotemem.agent.address import DEFAULT_PORT, EARLIER_DEFAULT_PORT

    folders = {Path.home() / ".quotemem"}
    if named := os.environ.get("QUOTEMEM_STATE_DIR"):
        folders.add(Path(named).expanduser())
    # Match capture.mjs ownerKey, including its shared default-port identity.
    number = EARLIER_DEFAULT_PORT if port == DEFAULT_PORT else port
    for host in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]", "[::]"):
        body = json.dumps(["owner", f"http://{host}:{number}", user_id],
                          ensure_ascii=False, separators=(",", ":"))
        owner = hashlib.sha256(body.encode()).hexdigest()[:16]
        for folder in folders:
            for suffix in (".json", ".time.json"):
                (folder / "forgotten" / (owner + suffix)).unlink(missing_ok=True)
