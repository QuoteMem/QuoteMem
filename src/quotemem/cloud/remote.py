"""A pinned HTTPS storage target. No redirects, cookies, proxies or bearer credentials."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import secrets
import ssl
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from quotemem.cloud.crypto import DeviceKey, RecoveryKey, cj
from quotemem.cloud.formats import MAX_MANIFEST_BYTES, CloudError, b64u, unb64u
from quotemem.cloud.state import Keys
from quotemem.cloud.target import (
    BlobMissing,
    TargetDenied,
    TargetFull,
    TargetInfo,
    TargetUnavailable,
)

LOCALHOST = "localhost"
SCHEME = "https"
LABEL = b"quotemem-cloud request v1"


class Removed(TargetDenied):
    """The recovery signer has enrolled a different home."""

    code = "cloud_replaced"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def certificate_pin(der: bytes) -> str:
    public = x509.load_der_x509_certificate(der).public_key()
    return digest(public.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo))


@dataclass(frozen=True)
class Server:
    """The restore locator, safe to show. Only the invitation contains a redemption code."""

    origin: str
    pin: str
    name: str

    @property
    def location(self) -> str:
        return f"{self.origin}#{self.pin}.{self.name}"

    @property
    def account(self) -> str:
        return digest(self.name.encode())

    @classmethod
    def parse(cls, location: str) -> Server:
        try:
            origin, suffix = location.split("#")
            pin, name = suffix.split(".")
            url = urlsplit(origin)
            host = url.hostname
            if host is None or url.scheme != SCHEME or not origin.isascii():
                raise ValueError
            if host != LOCALHOST:
                host = str(ipaddress.IPv4Address(host))
            if origin != f"{SCHEME}://{host}" + (f":{url.port}" if url.port else ""):
                raise ValueError
            if len(pin) != 64 or bytes.fromhex(pin).hex() != pin or len(name) != 20 \
                    or bytes.fromhex(name).hex() != name:
                raise ValueError
            return cls(origin, pin, name)
        except ValueError:
            raise CloudError("invalid_request", "Invalid QuoteMem server locator") from None

    @classmethod
    def invite(cls, code: object) -> tuple[Server, str]:
        if not isinstance(code, str) or len(code) > 512:
            raise CloudError("invalid_request")
        location, _, token = code.rpartition(".")
        try:
            if b64u(unb64u(token, 32)) != token:
                raise ValueError
        except ValueError:
            raise CloudError("invalid_request", "Invalid invitation") from None
        return cls.parse(location), token

    def connect(self) -> http.client.HTTPSConnection:
        """Check the pin on the connected socket before writing a request.

        A private localhost deployment uses the pinned key as its trust anchor. Public
        addresses require Web PKI as well. Never reconnect behind the pin check.
        """
        url = urlsplit(self.origin)
        context = ssl.create_default_context()
        if url.hostname == LOCALHOST:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        connection = http.client.HTTPSConnection(url.netloc, context=context, timeout=15)
        connection.auto_open = 0
        try:
            connection.connect()
            if not isinstance(connection.sock, ssl.SSLSocket):
                raise TargetDenied
            der = connection.sock.getpeercert(binary_form=True)
            if not der or not secrets.compare_digest(certificate_pin(der), self.pin):
                raise TargetDenied("The server certificate does not match the invitation")
            cert = x509.load_der_x509_certificate(der)
            if not cert.not_valid_before_utc.timestamp() <= time.time() \
                    <= cert.not_valid_after_utc.timestamp():
                raise TargetDenied("Server certificate outside its valid dates")
            return connection
        except BaseException:
            connection.close()
            raise


class RemoteTarget:
    """Use the home key for sync or the recovery signer for restore and takeover."""

    def __init__(self, server: Server, owner: Keys | RecoveryKey) -> None:
        self.server = server
        self.owner = owner
        self.free: int | None = None

    def headers(self, action: str, data: bytes, args: dict[str, str], operation: str,
                ) -> dict[str, str]:
        owner = self.owner
        request = {"account": self.server.account, "pin": self.server.pin,
                   "action": action, "digest": digest(data), "args": args,
                   "operation": operation, "time": int(time.time()), "nonce": secrets.token_hex(16)}
        if isinstance(owner, Keys):
            device = DeviceKey(owner.device_seed)
            public, signature = device.public, device.sign(LABEL, request)
        else:
            assert owner.signing is not None
            public = owner.signing_public
            signature = owner.signing.sign(LABEL + b"\0" + cj(request))
        return {"X-Request": b64u(cj(request)), "X-Signer": b64u(public),
                "X-Signature": b64u(signature), "Content-Type": "application/octet-stream"}

    def call(self, action: str, data: bytes = b"", **args: str) -> bytes:
        operation = secrets.token_hex(16)
        for attempt in range(3):
            try:
                connection = self.server.connect()
                try:
                    connection.request("POST", "/v1/" + action, data,
                                       self.headers(action, data, args, operation))
                    response = connection.getresponse()
                    status = response.status
                    result = response.read(MAX_MANIFEST_BYTES + 1)
                    if len(result) > MAX_MANIFEST_BYTES:
                        raise TargetDenied
                    if response.length:
                        # http.client returns what came of an answer that broke off.
                        raise http.client.IncompleteRead(result, response.length)
                    free = response.getheader("X-Free")
                    if free is not None:
                        self.free = int(free)
                finally:
                    connection.close()
                if status == 200:
                    if free is None:
                        raise http.client.HTTPException  # Another program's page.
                    return result
                if status == 404:
                    raise BlobMissing
                if status == 507:
                    raise TargetFull
                if status == 410:
                    raise Removed
                if status < 500 and status != 429:
                    raise TargetDenied("The server refused the request. Ask its operator whether "
                                       "the account is still open")
            except (OSError, http.client.HTTPException, ValueError):
                pass
            if attempt < 2:
                time.sleep(0.25 * (attempt + 1))
        raise TargetUnavailable

    def info(self) -> TargetInfo:
        return TargetInfo(self.server.location, self.server.origin, self.free)

    def available(self) -> bool:
        # A remote cannot be stat'ed. Only actual operations contact it.
        return True

    def read_marker(self) -> bytes | None:
        return self.call("marker") or None

    def write_marker(self, data: bytes) -> None:
        self.call("create", data)

    def put(self, key: str, data: bytes) -> None:
        self.call("put", data, key=key)

    def get(self, key: str) -> bytes:
        return self.call("get", key=key)

    def exists(self, key: str) -> bool:
        return self.call("exists", key=key) == b"1"

    def list(self, prefix: str) -> Iterator[str]:
        keys: Any = json.loads(self.call("list", prefix=prefix))
        if not isinstance(keys, list) or not all(isinstance(k, str)
                                                 for k in cast(list[object], keys)):
            raise TargetUnavailable
        yield from cast(list[str], keys)

    def delete(self, key: str) -> None:
        self.call("delete", key=key)

    def remove_prefix_dirs(self, prefix: str) -> None:
        pass

    def read_head(self) -> bytes | None:
        return self.call("head") or None

    def cas_head(self, expected: bytes | None, new: bytes | None) -> bool:
        assert isinstance(self.owner, Keys)
        return self.call("swap", new or b"", expected=digest(expected or b""),
                         recovery=b64u(self.owner.recovery_signing_public)) == b"1"

    def destroy(self) -> None:
        self.call("destroy")

    def sweep_temporary(self, older_than_s: float) -> None:
        pass
