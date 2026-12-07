"""Which user opened a loopback connection to the console (Linux).

A console link carries a one-time sign-in code, and on Linux every user can read the
command line of the browser it was given to. The service therefore trades a code only over
a connection opened by its own user: Linux lists every TCP socket of this network
namespace with the user that owns it in ``/proc/net/tcp`` and ``/proc/net/tcp6``, and the
client's own end of a connection is the entry whose local address is the client's and
whose remote address is the service's.

`socket_owner` reads that entry from the files' text; `peer_uid` reads the files. Each
address there is hexadecimal: IPv4 one 32-bit word, IPv6 four, each word in the host's
byte order; the port follows a colon, as four hexadecimal digits in network order. An
IPv4-mapped IPv6 address (``::ffff:127.0.0.1``) is the same address as its IPv4 form.
"""

from __future__ import annotations

import ipaddress
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Final, Literal

PROC_TABLES: Final = (Path("/proc/net/tcp"), Path("/proc/net/tcp6"))
NO_OWNER: Final = -1
"""The owner of a socket its program has closed (inode 0): no user, so no one's."""

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _plain(address: Address) -> Address:
    """An IPv4-mapped IPv6 address as IPv4; any other as it is."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _endpoint(field: str, byteorder: Literal["little", "big"]) -> tuple[Address, int] | None:
    """One ``ADDRESS:PORT`` field of a table, or None when it is not one."""
    text, _, port = field.partition(":")
    if len(text) not in (8, 32) or len(port) != 4:
        return None
    try:
        raw = b"".join(int(text[start:start + 8], 16).to_bytes(4, byteorder)
                       for start in range(0, len(text), 8))
        return _plain(ipaddress.ip_address(raw)), int(port, 16)
    except ValueError:
        return None


def _wanted(endpoint: tuple[str, int]) -> tuple[Address, int] | None:
    try:
        return _plain(ipaddress.ip_address(endpoint[0].strip("[]").split("%", 1)[0])), \
            endpoint[1]
    except ValueError:
        return None


def socket_owner(
    tables: Iterable[str], local: tuple[str, int], remote: tuple[str, int], *,
    byteorder: Literal["little", "big"] = sys.byteorder,
) -> int | None:
    """The uid owning the TCP socket from ``local`` to ``remote`` in the tables' text.

    Args:
        tables: The text of ``/proc/net/tcp`` and ``/proc/net/tcp6`` (header lines first).
        local: The socket's own address and port (the console request's client).
        remote: The address and port it is connected to (the console request's server).
        byteorder: The byte order of each 32-bit word of an address (the host's).

    Returns:
        The owner's uid; `NO_OWNER` for a socket its program has already closed; None when
        no entry matches. Lines that cannot be read are skipped.
    """
    want_local, want_remote = _wanted(local), _wanted(remote)
    if want_local is None or want_remote is None:
        return None
    for text in tables:
        for line in text.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 10:
                continue
            if _endpoint(parts[1], byteorder) != want_local \
                    or _endpoint(parts[2], byteorder) != want_remote:
                continue
            if not parts[7].isdigit() or not parts[9].isdigit():
                continue
            return NO_OWNER if int(parts[9]) == 0 else int(parts[7])
    return None


def peer_uid(client: tuple[str, int], server: tuple[str, int]) -> int | None:
    """The uid owning the client's end of a loopback connection to ``server``, read from
    `PROC_TABLES` on Linux; None elsewhere, when no entry matches or the files cannot be
    read."""
    if not sys.platform.startswith("linux"):
        return None
    texts: list[str] = []
    for table in PROC_TABLES:
        try:
            texts.append(table.read_text("ascii", errors="replace"))
        except OSError:
            continue
    return socket_owner(texts, client, server)
