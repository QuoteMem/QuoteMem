"""The keys and seals of the cloud copy.

- Recovery key: `X25519`, derived from the 32 bytes the 24 words encode
  (`HKDF`-SHA256, salt ``quotemem-cloud recovery v1``). The device keeps only its public
  half and its id; the private half exists in memory while the words are being checked.
- Recovery signing key: `Ed25519`, derived from the same 32 bytes with its own label. It
  certifies each device key that may write the copy (setup, a restore that takes the copy
  over, a new recovery key); the device keeps only its public half.
- Device key: `Ed25519`, one per data folder; it signs every head and manifest it writes.
- Epoch key: 32 random bytes per key version (epoch). Four keys are derived from it with
  the store id as salt: the chunk id key (HMAC-SHA256), the chunk key, the pack key and the
  body key (`AES-256-GCM`). Each manifest of the epoch carries the epoch key sealed to the
  recovery key (an ephemeral `X25519` exchange).

Every `AES-256-GCM` seal draws a fresh 12-byte nonce from the operating system. A chunk's
additional data binds it to its store, epoch and chunk id, and a pack's to its store, epoch
and pack id, so either moved anywhere else fails to open; the body's binds it to the
manifest's outer fields.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
import zlib
from dataclasses import dataclass
from typing import Final

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.core.identity import canonical_json

CHUNK_BYTES: Final = 65_536
"""The size of a page group, a multiple of every SQLite page size."""
PAD_BYTES: Final = 8_192
"""A chunk's record is padded to a multiple of this, hiding most of its size."""
MAX_BLOB_BYTES: Final = CHUNK_BYTES + PAD_BYTES + 32
"""The largest chunk blob: magic, nonce, a full group's padded record and the tag."""
PACK_BYTES: Final = 8 * 1_048_576
"""The plaintext size of a full pack; a pack that is not full is padded to `pack_size`."""
MAX_PACK_BYTES: Final = PACK_BYTES + 32
"""The largest pack blob: magic, nonce, a full pack and the tag."""
CHUNK_MAGIC: Final = b"QMC3"
PACK_MAGIC: Final = b"QMP3"
RECOVERY_SALT: Final = b"quotemem-cloud recovery v1"
RECOVERY_ID_PREFIX: Final = b"quotemem-cloud recovery id v1\0"
RECOVERY_SIGNING_INFO: Final = b"quotemem-cloud recovery signing v1"
WRAP_LABEL: Final = b"quotemem-cloud recovery-wrap v1"
CHUNK_ID_LABEL: Final = b"quotemem-cloud chunk-id v3"
CHUNK_LABEL: Final = b"quotemem-cloud chunk v3"
PACK_LABEL: Final = b"quotemem-cloud pack v3"
BODY_LABEL: Final = b"quotemem-cloud body v3"


def pack_size(length: int) -> int:
    """The padded plaintext size of a pack that is not full: the smallest size of the form
    ``m * 2**k`` with ``8 <= m < 16`` (three significant bits) that holds ``length``, and at
    least `PAD_BYTES`. A folder observer learns a partial pack's size to within an eighth."""
    if length <= PAD_BYTES:
        return PAD_BYTES
    step = 1 << (length.bit_length() - 4)
    return -(-length // step) * step


def valid_pack_size(size: int) -> bool:
    """Whether ``size`` is a pack plaintext size: `PACK_BYTES` or a `pack_size` value."""
    return size == PACK_BYTES or (PAD_BYTES <= size <= PACK_BYTES and pack_size(size) == size)


class SealBroken(ValueError):
    """A seal, signature or chunk record that does not verify."""


def cj(value: object) -> bytes:
    """The canonical JSON bytes every signed or sealed document is made of."""
    return canonical_json(value).encode("utf-8")


def hkdf(ikm: bytes, *, salt: bytes, info: bytes, length: int = 32) -> bytes:
    """`HKDF`-SHA256."""
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def seal(key: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    """(nonce, ciphertext with tag) of one `AES-256-GCM` seal under a fresh random nonce."""
    nonce = os.urandom(12)
    return nonce, AESGCM(key).encrypt(nonce, plaintext, aad)


def unseal(key: bytes, nonce: bytes, sealed: bytes, aad: bytes) -> bytes:
    """Open one seal.

    Raises:
        SealBroken: For a wrong key, nonce, additional data or a changed ciphertext.
    """
    try:
        return AESGCM(key).decrypt(nonce, sealed, aad)
    except (InvalidTag, ValueError):
        raise SealBroken("The seal does not open") from None


# Recovery key ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RecoveryKey:
    """The recovery key pair and the recovery signing key; the private halves only while
    the words are being checked."""

    public: bytes
    key_id: str
    private: X25519PrivateKey | None = None
    signing_public: bytes = b""
    signing: Ed25519PrivateKey | None = None


def recovery_key_id(public: bytes) -> str:
    """The recovery key's id: 16 bytes of a labelled SHA-256 of its public key, in hex."""
    return hashlib.sha256(RECOVERY_ID_PREFIX + public).digest()[:16].hex()


def recovery_key(entropy: bytes) -> RecoveryKey:
    """The recovery key pair and the recovery signing key of the 32 bytes the words
    encode."""
    seed = hkdf(entropy, salt=RECOVERY_SALT, info=b"x25519")
    private = X25519PrivateKey.from_private_bytes(seed)
    public = private.public_key().public_bytes_raw()
    signing = Ed25519PrivateKey.from_private_bytes(
        hkdf(entropy, salt=RECOVERY_SALT, info=RECOVERY_SIGNING_INFO))
    return RecoveryKey(public, recovery_key_id(public), private,
                       signing.public_key().public_bytes_raw(), signing)


def _wrap_aad(store_id: str, epoch: int, key_id: str) -> bytes:
    return WRAP_LABEL + b"\0" + cj({"store_id": store_id, "epoch": epoch,
                                    "recovery_key_id": key_id})


def wrap_epoch_key(epoch_key: bytes, recovery_public: bytes, *, store_id: str,
                   epoch: int) -> dict[str, bytes | str]:
    """Seal an epoch key to the recovery key: ``key_id``, ``ephemeral``, ``nonce``, ``sealed``."""
    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = ephemeral.public_key().public_bytes_raw()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recovery_public))
    key_id = recovery_key_id(recovery_public)
    wrap = hkdf(shared, salt=ephemeral_public + recovery_public, info=WRAP_LABEL)
    nonce, sealed = seal(wrap, epoch_key, _wrap_aad(store_id, epoch, key_id))
    return {"key_id": key_id, "ephemeral": ephemeral_public, "nonce": nonce, "sealed": sealed}


def unwrap_epoch_key(recovery: RecoveryKey, *, ephemeral: bytes, nonce: bytes, sealed: bytes,
                     store_id: str, epoch: int) -> bytes:
    """The epoch key a manifest seals to ``recovery`` (which holds its private half).

    Raises:
        SealBroken: When it does not open with this key.
    """
    if recovery.private is None:
        raise SealBroken("The recovery key's private half is not available")
    try:
        shared = recovery.private.exchange(X25519PublicKey.from_public_bytes(ephemeral))
    except ValueError:
        raise SealBroken("The ephemeral key is invalid") from None
    wrap = hkdf(shared, salt=ephemeral + recovery.public, info=WRAP_LABEL)
    key = unseal(wrap, nonce, sealed, _wrap_aad(store_id, epoch, recovery.key_id))
    if len(key) != 32:
        raise SealBroken("The epoch key is not 32 bytes")
    return key


# Device key ------------------------------------------------------------------------------
class DeviceKey:
    """This data folder's signing key."""

    def __init__(self, seed: bytes) -> None:
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        self.public = self._key.public_key().public_bytes_raw()

    def sign(self, label: bytes, document: object) -> bytes:
        """The signature of ``label``, NUL and the canonical bytes of ``document``."""
        return self._key.sign(label + b"\0" + cj(document))


def verify_signature(public: bytes, label: bytes, document: object, signature: bytes) -> bool:
    """Whether ``signature`` is ``public``'s over ``label``, NUL and ``document``."""
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, label + b"\0" + cj(document))
    except (InvalidSignature, ValueError):
        return False
    return True


# Epoch keys and chunks ------------------------------------------------------------------
@dataclass(frozen=True)
class EpochKeys:
    """The four keys derived from one epoch key."""

    store_id: str
    epoch: int
    id_key: bytes
    chunk_key: bytes
    body_key: bytes
    pack_key: bytes

    @classmethod
    def derive(cls, epoch_key: bytes, *, store_id: str, epoch: int) -> EpochKeys:
        salt = bytes.fromhex(store_id)
        return cls(store_id, epoch, hkdf(epoch_key, salt=salt, info=CHUNK_ID_LABEL),
                   hkdf(epoch_key, salt=salt, info=CHUNK_LABEL),
                   hkdf(epoch_key, salt=salt, info=BODY_LABEL),
                   hkdf(epoch_key, salt=salt, info=PACK_LABEL))

    def _pack_aad(self, pack_id: str) -> bytes:
        return PACK_LABEL + b"\0" + cj({"store_id": self.store_id, "epoch": self.epoch,
                                        "pack_id": pack_id})

    def seal_pack(self, pack_id: str, plaintext: bytes) -> bytes:
        """The blob of one pack whose padded plaintext is ``plaintext``."""
        if not valid_pack_size(len(plaintext)):
            raise ValueError("The pack is not of a pack size")
        nonce, sealed = seal(self.pack_key, plaintext, self._pack_aad(pack_id))
        return PACK_MAGIC + nonce + sealed

    def open_pack(self, pack_id: str, blob: bytes) -> bytes:
        """The padded plaintext a pack blob holds.

        Raises:
            SealBroken: For a wrong magic, size or tag, or a pack moved from another id,
                epoch or store.
        """
        if not valid_pack_size(len(blob) - 32) or blob[:4] != PACK_MAGIC:
            raise SealBroken("Not a pack")
        return unseal(self.pack_key, blob[4:16], blob[16:], self._pack_aad(pack_id))

    def chunk_id(self, piece: bytes) -> str:
        """The chunk id of one plaintext piece: its keyed HMAC-SHA256, in hex."""
        return hmac.new(self.id_key, piece, hashlib.sha256).hexdigest()

    def _chunk_aad(self, chunk_id: str) -> bytes:
        return CHUNK_LABEL + b"\0" + cj({"store_id": self.store_id, "epoch": self.epoch,
                                         "chunk_id": chunk_id})

    def seal_chunk(self, chunk_id: str, piece: bytes) -> bytes:
        """The blob of one piece: compressed when that is shorter, padded, sealed."""
        if len(piece) > CHUNK_BYTES:
            raise ValueError("The chunk is too large")
        packed = zlib.compress(piece, 6)
        codec, payload = (1, packed) if len(packed) < len(piece) else (0, piece)
        record = struct.pack(">BI", codec, len(payload)) + payload
        record += bytes(-len(record) % PAD_BYTES)
        nonce, sealed = seal(self.chunk_key, record, self._chunk_aad(chunk_id))
        return CHUNK_MAGIC + nonce + sealed

    def open_chunk(self, chunk_id: str, blob: bytes) -> bytes:
        """The piece a blob holds, checked against its chunk id.

        Raises:
            SealBroken: For a wrong magic, tag, codec or length, or a piece whose keyed
                hash is not the chunk id.
        """
        if not 32 + PAD_BYTES <= len(blob) <= MAX_BLOB_BYTES \
                or (len(blob) - 32) % PAD_BYTES or blob[:4] != CHUNK_MAGIC:
            raise SealBroken("Not a chunk")
        record = unseal(self.chunk_key, blob[4:16], blob[16:], self._chunk_aad(chunk_id))
        codec, length = struct.unpack(">BI", record[:5])
        if codec not in (0, 1) or length > len(record) - 5 \
                or record[5 + length:].strip(b"\x00"):
            raise SealBroken("The chunk record is invalid")
        payload = record[5:5 + length]
        if codec == 1:
            unpacker = zlib.decompressobj()
            try:
                piece = unpacker.decompress(payload, CHUNK_BYTES + 1)
            except zlib.error:
                raise SealBroken("The chunk does not decompress") from None
            if len(piece) > CHUNK_BYTES or unpacker.unconsumed_tail \
                    or unpacker.unused_data or not unpacker.eof:
                raise SealBroken("The chunk is too large")
        else:
            piece = payload
        if len(piece) > CHUNK_BYTES or not hmac.compare_digest(self.chunk_id(piece), chunk_id):
            raise SealBroken("The chunk does not match its id")
        return piece

    def body_aad(self, header: dict[str, object]) -> bytes:
        """The additional data of a manifest body: its outer fields."""
        return BODY_LABEL + b"\0" + cj(header)
