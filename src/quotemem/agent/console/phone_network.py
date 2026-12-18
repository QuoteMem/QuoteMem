"""Local interface facts and private TLS material for the phone listener."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import string
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from quotemem.core.platform_files import open_private_file, sync_directory

_ULA = ipaddress.IPv6Network("fd00::/8")
_CAPTIVE = "captive"
_PORTAL = "portal"
_WINDOWS = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Get-NetConnectionProfile | ForEach-Object {
  $p=$_
  if ($p.NetworkCategory -ne 'Public') {
    Get-NetIPAddress -InterfaceIndex $p.InterfaceIndex -AddressState Preferred |
      ForEach-Object { "$($_.IPAddress) $($_.PrefixLength) $($p.InterfaceAlias)`t$($p.Name)" }
  }
}
"""
_MACOS = "darwin"
_ADDRESS_TYPES = {"inet": 4, "inet6": 6}
_SYS_NET = Path("/sys/class/net")


class Link(NamedTuple):
    """An opaque network identity ("" when the OS gives none) and the address's prefix."""

    network: str
    prefix: int


class Row(NamedTuple):
    """One address as the OS reports it. ``anchor`` identifies the network: the gateway's
    hardware address or the Windows profile. ``name`` is the readable network name when the
    OS gives one."""

    address: str
    prefix: int
    interface: str
    anchor: str
    name: str


def _labels() -> dict[str, Any]:
    """The packaged data: name warnings in every language and the OS output markers."""
    labels: dict[str, Any] = json.loads(
        Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    return labels


def private(address: str) -> bool:
    """Accept only the four LAN ranges. Exclude zone identifiers and mapped addresses."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        return ip.scope_id is None and ip in _ULA
    first, second = ip.packed[:2]
    return (first == 10 or (first == 172 and 16 <= second <= 31)
            or (first == 192 and second == 168))


def _read(*args: str) -> str:
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=4,
                                   encoding="utf-8", errors="replace")


def _optional(*args: str) -> str:
    """A fact that only strengthens the identity. Its absence leaves the identity unknown."""
    try:
        return _read(*args)
    except (OSError, subprocess.SubprocessError):
        return ""


def _after(fields: list[str], marker: str) -> str:
    """The field that follows ``marker`` in one line of command output, or ""."""
    return fields[fields.index(marker) + 1] if marker in fields[:-1] else ""


def _number(text: str, base: int = 10) -> int | None:
    try:
        return int(text, base)
    except ValueError:
        return None


def _mac(text: str) -> str:
    """Six hexadecimal octets joined by colons, else "" (an incomplete or failed entry)."""
    parts = text.lower().split(":")
    return text.lower() if len(parts) == 6 and all(
        0 < len(part) <= 2 and not part.strip(string.hexdigits) for part in parts) else ""


def _gateway(interface: str, gateways: dict[str, list[str]],
             neighbours: dict[tuple[str, str], str]) -> str:
    return next((neighbours[gateway, interface] for gateway in gateways.get(interface, [])
                 if (gateway, interface) in neighbours), "")


def _macos(words: dict[str, str]) -> list[Row]:
    """macOS no longer names the Wi-Fi to ``networksetup``; the gateway identifies it."""
    facts = _read("/usr/sbin/scutil", "--nwi")
    if _CAPTIVE in facts.lower():
        return []
    active = set(facts.split())
    neighbours: dict[tuple[str, str], str] = {}
    for line in _optional("/usr/sbin/arp", "-an").splitlines():
        fields = line.split()
        mac = _mac(_after(fields, words["at"]))
        if len(fields) > 1 and mac:
            neighbours[fields[1].strip("()"), _after(fields, words["on"])] = mac
    gateways: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    rows: list[Row] = []
    interface = ""
    for line in _read("/sbin/ifconfig", "-a").splitlines():
        fields = line.split()
        if not line.startswith(("\t", " ")):
            interface = line.partition(":")[0]
            continue
        mask = _number(_after(fields, words["netmask"]), 16)
        prefix = _number(_after(fields, words["prefixlen"])) if mask is None else (
            bin(mask).count("1"))
        if (not interface.startswith("en") or interface not in active or len(fields) < 2
                or fields[0] not in _ADDRESS_TYPES or prefix is None or not private(fields[1])):
            continue
        if interface not in names:
            route = _optional("/sbin/route", "-n", "get", "-ifscope", interface, "default")
            gateways[interface] = [gateway for row in route.splitlines()
                                   if (gateway := _after(row.split(), words["gateway"]))]
            ssid = _optional("/usr/sbin/networksetup", "-getairportnetwork", interface).strip()
            names[interface] = ssid.removeprefix(words["ssid"]) if ssid.startswith(
                words["ssid"]) else ""
        rows.append(Row(fields[1], prefix, interface,
                        _gateway(interface, gateways, neighbours), names[interface]))
    return rows


def _linux(words: dict[str, str]) -> list[Row]:
    """NetworkManager adds the profile name and the portal check when it is installed."""
    profiles: dict[str, str] = {}
    if shutil.which("nmcli"):
        if _read("nmcli", "-t", "networking", "connectivity").strip() == _PORTAL:
            return []
        for line in _read("nmcli", "-t", "-f", "DEVICE,NAME", "connection", "show",
                          "--active").splitlines():
            device, _, name = line.partition(":")
            profiles.setdefault(device, name)
    gateways: dict[str, list[str]] = {}
    for family in ("-4", "-6"):
        for line in _optional("ip", family, "route", "show", "default").splitlines():
            fields = line.split()
            via, device = _after(fields, words["via"]), _after(fields, words["dev"])
            if fields[:1] == [words["default"]] and via and device:
                gateways.setdefault(device, []).append(via)
    neighbours: dict[tuple[str, str], str] = {}
    for line in _optional("ip", "neigh", "show").splitlines():
        fields = line.split()
        mac = _mac(_after(fields, words["lladdr"]))
        if mac:
            neighbours[fields[0], _after(fields, words["dev"])] = mac
    rows: list[Row] = []
    for line in _read("ip", "-o", "addr", "show", "up", "scope", "global").splitlines():
        fields = line.split()
        if len(fields) < 4 or not (_SYS_NET / fields[1] / "device").exists():
            continue
        address, _, length = fields[3].partition("/")
        prefix = _number(length)
        if prefix is not None:
            rows.append(Row(address, prefix, fields[1],
                            _gateway(fields[1], gateways, neighbours),
                            profiles.get(fields[1], "")))
    return rows


def _interfaces(words: dict[str, str]) -> list[Row]:
    """Addresses and network facts from the OS. Never call a connectivity service."""
    if sys.platform == "win32":
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        rows: list[Row] = []
        for line in _read(str(ps), "-NoProfile", "-NonInteractive", "-Command",
                          _WINDOWS).splitlines():
            head, _, name = line.partition("\t")
            fields = head.split(" ", 2)
            prefix = _number(fields[1]) if len(fields) == 3 else None
            if prefix is not None:
                rows.append(Row(fields[0], prefix, fields[2], name, name))
        return rows
    return _macos(words) if sys.platform == _MACOS else _linux(words)


def addresses() -> dict[str, Link]:
    """Map eligible addresses to an opaque network identity for change detection.

    The identity covers the interface, its subnet, the gateway's hardware address (the
    Windows profile on Windows) and the network name when the OS gives one. Without the
    gateway or profile it is unknown (""), and the phone never reopens on its own.
    """
    try:
        labels = _labels()
        prefixes: tuple[str, ...] = tuple(labels["hotspot_prefixes"])
        groups: dict[str, list[str]] = labels["profile_warnings"]
        warnings = [word for group in groups.values() for word in group]
        links: dict[str, Link] = {}
        for row in _interfaces(labels["os_output"]):
            if (not private(row.address) or row.address.startswith(prefixes)
                    or any(word in row.name.lower() for word in warnings)):
                continue
            subnet = ipaddress.ip_interface(f"{row.address}/{row.prefix}").network
            facts = "\n".join((row.interface, str(subnet), row.anchor, row.name))
            links[str(ipaddress.ip_address(row.address))] = Link(
                hashlib.sha256(facts.encode()).hexdigest() if row.anchor else "", row.prefix)
        return links
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def read_private(path: Path) -> bytes:
    """Read an owner-only regular file without following links."""
    with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
        return stream.read()


def replace_private(path: Path, data: bytes) -> None:
    """Replace a private file without a window of broader access."""
    stage = path.with_suffix("." + secrets.token_hex(12))
    descriptor = open_private_file(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        stage.replace(path)
        sync_directory(path.parent)
    finally:
        stage.unlink(missing_ok=True)


def certificate(folder: Path, address: str) -> tuple[tuple[str, str], str]:
    """Reuse the installation key and renew the leaf on an address change or expiry."""
    if not private(address):
        raise ValueError("A private address is required")
    key_path, cert_path = folder / "key.pem", folder / "cert.pem"
    try:
        key = serialization.load_pem_private_key(read_private(key_path), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(
                key.curve, ec.SECP256R1):
            raise ValueError("Invalid phone key")
    except FileNotFoundError:
        key = ec.generate_private_key(ec.SECP256R1())
        replace_private(key_path, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
    now = datetime.now(UTC)
    san = x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))])
    try:
        cert = x509.load_pem_x509_certificate(read_private(cert_path))
    except FileNotFoundError:
        cert = None
    if (cert is None or cert.not_valid_after_utc <= now + timedelta(days=1)
            or cert.public_key() != key.public_key()
            or cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value != san):
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "QuoteMem")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=365))
                .add_extension(san, critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
                .sign(key, hashes.SHA256()))
        replace_private(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    return (str(cert_path), str(key_path)), cert.fingerprint(hashes.SHA256()).hex(":").upper()
