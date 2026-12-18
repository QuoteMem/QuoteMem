"""The user QuoteMem stores under when a request names none: one person on one computer is one
user.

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

import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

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
    user = environment.get("QUOTEMEM_USER_ID") or os_user_name(account) or FALLBACK_USER_ID
    return user[:MAX_USER_ID_CHARS]


def plugin_settings_file(environment: Mapping[str, str]) -> Path:
    """The plugins' settings file: ``QUOTEMEM_ENV_FILE``, else ``~/.quotemem/env``."""
    named = environment.get("QUOTEMEM_ENV_FILE")
    return Path(named) if named else Path.home() / ".quotemem" / "env"


def saved_user_id(path: Path) -> str | None:
    """``QUOTEMEM_USER_ID`` of a ``NAME=value`` settings file, read as the plugins read it
    (``export``, comments and one pair of quotes allowed), else None."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_SETTINGS_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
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
    return found or None


def plugin_user_id(environment: Mapping[str, str],
                   account: Callable[[], str | None] | None = None) -> str:
    """The user the plugins store under: ``QUOTEMEM_USER_ID``, else the name saved in the
    plugins' settings file, else the OS account name, else ``default``."""
    user = (environment.get("QUOTEMEM_USER_ID")
            or saved_user_id(plugin_settings_file(environment))
            or os_user_name(account) or FALLBACK_USER_ID)
    return user[:MAX_USER_ID_CHARS]


MULTI_USER_VARIABLE: Final = "QUOTEMEM_MULTI_USER"
"""Set to ``1`` to keep every ``user_id`` a separate user."""

MAIN_USER_FILE: Final = "main-user"
"""Where a service with no configured user keeps the main user it chose at its first start."""


def multi_user(environment: Mapping[str, str]) -> bool:
    """Whether ``QUOTEMEM_MULTI_USER`` turns multi-user mode on."""
    return environment.get(MULTI_USER_VARIABLE, "").strip() == "1"


def kept_main_user(data_dir: Path, candidate: str) -> str:
    """The main user of a service with no configured user: the one its first start kept in
    ``data_dir``, else ``candidate``, which is kept now (mode 0600).

    Raises:
        QuoteMemError: ``workspace_unsafe`` for a file that is not this user's private file.
        OSError: When the file cannot be read or written.
    """
    from quotemem.core.platform_files import open_private_file

    path = data_dir / MAIN_USER_FILE
    try:
        descriptor = open_private_file(path, os.O_RDONLY)
    except FileNotFoundError:
        pass
    else:
        with os.fdopen(descriptor, "rb") as kept:
            text = kept.read(4 * MAX_USER_ID_CHARS + 1).decode("utf-8", "replace").strip()
        if text:
            return text[:MAX_USER_ID_CHARS]
    descriptor = open_private_file(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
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
