"""The original bytes of an Evidence part's withheld ranges, kept sealed.

Once a forget's final scan passes, the part's stored text keeps each withheld byte only as a
fill character (``core.scrub``). The original bytes of every withheld range are kept in one
`SealedBytesV1` on one of the part's withheld ranges, encrypted with AES-256-GCM under a key the
Writer derives from the store's key file (``tenant.key``), so ``memory.db``, its write-ahead log
and a copy of either hold no withheld word in plain text. The sealed value is bound to its part:
it opens only on the part it was written for.

The forget code reads a part's original bytes through `original_text` and `original_row`,
because a later forget recognises an earlier request, or a value written another way, by the
words it withheld. Everything else reads the stored text: it has the same length, byte
offsets, word starts and sentence ends, and every reader that shows, searches or embeds a
part already replaces its withheld bytes (``core.forget_remainder.readable_text``).

A forget's tombstone keeps the statement it forgot sealed the same way, in its ``statement``
(``core.entities.is_sealed_statement``), bound to the tombstone, and stores its
``statement_digest`` keyed (`WithheldSeal.forgotten_key`, ``store.sealed_rows``). The code that
checks a new fact, a later forget and an export against what was forgotten reads it through
`opened_tombstone`; nothing shows it. A prepared forget plan's record keeps the user's words of
its fact sealed the same way, bound to the plan (`WithheldSeal.seal_words`), for its
confirmation alone.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from quotemem.core.entities import (
    SEALED_ALPHABET,
    SEALED_STATEMENT_PREFIX,
    is_sealed_statement,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json
from quotemem.core.scrub import scrub_text

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

Row = Mapping[str, Any]

KEY_PURPOSE: Final = "withheld-seal-key"
"""The purpose the Writer's keyed digest derives the seal key under; nothing stores it."""
FORGOTTEN_PURPOSE: Final = "forgotten-statement"
"""The purpose a forgotten statement's digest is keyed under (`WithheldSeal.forgotten_key`)."""
_NONCE_BYTES: Final = 12
_DECODE: Final = {char: value for value, char in enumerate(SEALED_ALPHABET)}
_LETTERS: Final = str.maketrans("0123456789abcdef", SEALED_ALPHABET)


def encode(data: bytes) -> str:
    """``data`` written in `SEALED_ALPHABET`, two letters a byte."""
    return data.hex().translate(_LETTERS)


def decode(text: str) -> bytes:
    """The bytes `encode` wrote as ``text``."""
    if len(text) % 2:
        raise QuoteMemError("schema_invalid", "A sealed value has an odd length")
    try:
        return bytes(_DECODE[text[index]] << 4 | _DECODE[text[index + 1]]
                     for index in range(0, len(text), 2))
    except KeyError:
        raise QuoteMemError("schema_invalid", "A sealed value has a foreign letter") from None


class WithheldSeal:
    """Seal and open the withheld bytes of one store's Evidence parts.

    Args:
        bind_content: The Writer's tenant-keyed digest; the seal key is derived from it once
            and never leaves this object.
    """

    def __init__(self, bind_content: Callable[[str, object], object]) -> None:
        derived = str(bind_content(KEY_PURPOSE, {"v": 1})).encode("utf-8")
        self._aead = AESGCM(hashlib.sha256(derived).digest())
        self._bind = bind_content

    def forgotten_key(self, digest: str) -> str:
        """A forgotten statement's ``digest`` keyed with the store's key, in hex: the form a
        tombstone stores it in (``store.sealed_rows``). Without ``tenant.key`` it cannot be
        matched to a guessed statement."""
        return hashlib.sha256(str(self._bind(FORGOTTEN_PURPOSE, digest)).encode("utf-8")
                              ).hexdigest()

    def seal(self, scope_id: str, evidence_id: str, plaintext: bytes) -> dict[str, str]:
        """``plaintext`` sealed for one part under a fresh nonce, as `SealedBytesV1` JSON."""
        return self.seal_bytes(_associated(scope_id, evidence_id), plaintext)

    def open(self, scope_id: str, evidence_id: str, sealed: Row) -> bytes:
        """The plaintext of a part's ``sealed`` value.

        Raises:
            QuoteMemError: ``parity_mismatch`` when it fails authentication (edited, moved to
                another part, or sealed under another key).
        """
        return self.open_bytes(_associated(scope_id, evidence_id), sealed,
                               "A part's sealed bytes failed authentication")

    def seal_bytes(self, associated: bytes, plaintext: bytes) -> dict[str, str]:
        """``plaintext`` sealed under a fresh nonce for the row ``associated`` names, as
        `SealedBytesV1` JSON."""
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, plaintext, associated)
        return {"key": "tenant-v1", "nonce": encode(nonce), "ciphertext": encode(ciphertext)}

    def open_bytes(self, associated: bytes, sealed: Row, refusal: str) -> bytes:
        """The plaintext of a ``sealed`` value written for the row ``associated`` names.

        Raises:
            QuoteMemError: ``parity_mismatch`` (``refusal``) when it fails authentication.
        """
        try:
            return self._aead.decrypt(decode(sealed["nonce"]), decode(sealed["ciphertext"]),
                                      associated)
        except InvalidTag:
            raise QuoteMemError("parity_mismatch", refusal) from None

    def seal_statement(self, scope_id: str, tombstone_id: str, statement: str) -> str:
        """A tombstone's ``statement`` sealed for that tombstone under a fresh nonce, in its
        stored form (``core.entities.SEALED_STATEMENT_PREFIX``)."""
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, statement.encode("utf-8"),
                                        _tombstone(scope_id, tombstone_id))
        return SEALED_STATEMENT_PREFIX + encode(nonce + ciphertext)

    def open_statement(self, scope_id: str, tombstone_id: str, sealed: str) -> str:
        """The statement a tombstone's sealed ``statement`` holds.

        Raises:
            QuoteMemError: ``parity_mismatch`` when it fails authentication.
        """
        data = decode(sealed.removeprefix(SEALED_STATEMENT_PREFIX))
        try:
            return self._aead.decrypt(data[:_NONCE_BYTES], data[_NONCE_BYTES:],
                                      _tombstone(scope_id, tombstone_id)).decode("utf-8")
        except InvalidTag:
            raise QuoteMemError("parity_mismatch",
                                "A tombstone's sealed statement failed authentication") from None

    def seal_words(self, scope_id: str, plan: str, words: str) -> str:
        """The user's ``words`` of a prepared forget plan's fact sealed for that plan under a
        fresh nonce, in a sealed statement's form."""
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, words.encode("utf-8"), _plan(scope_id, plan))
        return SEALED_STATEMENT_PREFIX + encode(nonce + ciphertext)

    def open_words(self, scope_id: str, plan: str, sealed: str) -> str:
        """The words a plan's sealed words hold (`seal_words`).

        Raises:
            QuoteMemError: ``parity_mismatch`` when they fail authentication.
        """
        data = decode(sealed.removeprefix(SEALED_STATEMENT_PREFIX))
        try:
            return self._aead.decrypt(data[:_NONCE_BYTES], data[_NONCE_BYTES:],
                                      _plan(scope_id, plan)).decode("utf-8")
        except InvalidTag:
            raise QuoteMemError("parity_mismatch",
                                "A plan's sealed words failed authentication") from None


def _associated(scope_id: str, evidence_id: str) -> bytes:
    return canonical_json({"v": 1, "purpose": "withheld-seal", "scope": scope_id,
                           "evidence": evidence_id}).encode("utf-8")


def _tombstone(scope_id: str, tombstone_id: str) -> bytes:
    return canonical_json({"v": 1, "purpose": "tombstone-seal", "scope": scope_id,
                           "tombstone": tombstone_id}).encode("utf-8")


def _plan(scope_id: str, plan: str) -> bytes:
    return canonical_json({"v": 1, "purpose": "plan-words-seal", "scope": scope_id,
                           "plan": plan}).encode("utf-8")


def sealed_of(row: Row) -> Row | None:
    """The sealed value a part's withheld ranges carry, or None."""
    for span in cast(list[Row], row.get("withheld_spans") or []):
        if span.get("sealed") is not None:
            return cast(Row, span["sealed"])
    return None


def _entries(seal: WithheldSeal, row: Row) -> list[tuple[int, int, bytes]]:
    sealed = sealed_of(row)
    if sealed is None:
        return []
    found = json.loads(seal.open(row["scope_id"], row["object_id"], sealed))
    return [(start, end, base64.b64decode(data)) for start, end, data in found]


def restore(seal: WithheldSeal, row: Row) -> str:
    """The text of a part with its sealed bytes put back."""
    entries = _entries(seal, row)
    if not entries:
        return cast(str, row["text"])
    raw = bytearray(cast(str, row["text"]).encode("utf-8"))
    base = cast(int, row["byte_start"])
    for start, end, data in entries:
        if len(data) != end - start:
            raise QuoteMemError("parity_mismatch", "A part's sealed bytes do not fit its ranges")
        raw[start - base:end - base] = data
    return raw.decode("utf-8")


def original_text(writer: Writer, row: Row) -> str:
    """The text a part was received with: its stored text, its sealed bytes put back."""
    return restore(writer.withheld_seal(), row)


def original_row(writer: Writer | Callable[[], Writer],
                 row: dict[str, Any] | None) -> dict[str, Any] | None:
    """``row`` as the forget code reads it: an Evidence part with its sealed bytes put back
    in ``text``, for reading only. A row without sealed bytes, and None, come back as they
    are, the Writer unread (``writer`` may be a function giving it). Never write the
    result."""
    if row is None or sealed_of(row) is None:
        return row
    return restored_row((writer() if callable(writer) else writer).withheld_seal(), row)


def restored_row(seal: WithheldSeal, row: Mapping[str, Any]) -> dict[str, Any]:
    """An Evidence row with its sealed bytes put back in ``text``, for reading only: what the
    forget code and the in-memory read projection read. ``content_hash`` stays the digest of
    the stored text, so no digest of the withheld bytes leaves the seal."""
    if sealed_of(row) is None:
        return dict(row)
    return {**row, "text": restore(seal, row)}


def original_rows(writer: Writer, rows: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """`original_row` of each row."""
    for row in rows:
        yield cast(dict[str, Any], original_row(writer, row))


def merged_ranges(row: Row) -> list[tuple[int, int]]:
    """A part's withheld ranges, overlapping and adjacent ones merged, in order."""
    merged: list[list[int]] = []
    for start, end in sorted((cast(int, span["byte_start"]), cast(int, span["byte_end"]))
                             for span in cast(list[Row], row["withheld_spans"])):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def place_seal(spans: Sequence[Row], sealed: Row | None) -> list[dict[str, Any]]:
    """``spans`` with ``sealed`` on the last one and on no other."""
    placed = [{key: value for key, value in span.items() if key != "sealed"} for span in spans]
    if sealed is not None and placed:
        placed[-1] = {**placed[-1], "sealed": dict(sealed)}
    return placed


def filled_row(seal: WithheldSeal, row: Row) -> dict[str, Any] | None:
    """An active part with every withheld byte filled (``core.scrub.scrub_text``) and the
    original bytes of every withheld range sealed, or None when nothing is left to fill.
    Filling a filled part again finds nothing."""
    if row["state"] != "active" or not row["withheld_spans"]:
        return None
    ranges = merged_ranges(row)
    base = cast(int, row["byte_start"])
    text = scrub_text(cast(str, row["text"]), base, ranges)
    if text == row["text"]:
        return None
    original = restore(seal, row)
    raw = original.encode("utf-8")
    text = scrub_text(original, base, ranges)
    plaintext = canonical_json([
        [start, end, base64.b64encode(raw[start - base:end - base]).decode("ascii")]
        for start, end in ranges
    ]).encode("utf-8")
    sealed = seal.seal(row["scope_id"], row["object_id"], plaintext)
    return {**row, "text": text,
            "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "withheld_spans": place_seal(cast(list[Row], row["withheld_spans"]), sealed)}


def sealed_tombstone(seal: WithheldSeal, row: Mapping[str, Any]) -> dict[str, Any]:
    """A new tombstone row with its statement sealed for it, as a forget writes it."""
    if is_sealed_statement(row["statement"], row["statement_digest"]):
        return dict(row)
    return {**row, "statement": seal.seal_statement(
        row["scope_id"], row["object_id"], row["statement"])}


def opened_tombstone(writer: Writer | Callable[[], Writer],
                     row: dict[str, Any] | None) -> dict[str, Any] | None:
    """A tombstone row with its sealed statement opened, for reading only; a tombstone whose
    statement is not sealed, and None, come back as they are, the Writer unread (``writer``
    may be a function giving it). Never write the result."""
    if row is None or not is_sealed_statement(row["statement"], row["statement_digest"]):
        return row
    seal = (writer() if callable(writer) else writer).withheld_seal()
    return {**row, "statement": seal.open_statement(
        row["scope_id"], row["object_id"], row["statement"])}


def opened_tombstones(writer: Writer | Callable[[], Writer],
                      rows: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """`opened_tombstone` of each row."""
    for row in rows:
        yield cast(dict[str, Any], opened_tombstone(writer, row))

