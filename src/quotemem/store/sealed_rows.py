"""The stored form of memory versions a forget or a privacy erase sealed, and of tombstone
digests.

A forget, and a privacy erase, keep a memory's earlier versions (History, Why and ``as_of``
read them) but store each version they changed sealed: its ``snapshot`` column holds an
envelope, ``{"sealed": SealedBytesV1, "embedding": [...]}``, whose sealed part is the snapshot
without its vector, with the row's ``content_hash`` and a digest of the vector, encrypted with
AES-256-GCM under the key the Writer derives from the store's key file
(``store.withheld_bytes``) and bound to that version. Its ``content_hash`` column holds the
envelope's integrity digest. Every other column is unchanged.

A tombstone whose statement is sealed stores its ``statement_digest`` keyed with the store's
key (``WithheldSeal.forgotten_key``): the digest of a short statement as said could confirm a
guessed value. The Writer keys it when it writes the row (`encode_row`); the logical row keeps
the plain digest, which a reader recomputes from the opened statement and checks against the
stored one. A lookup by digest asks for both forms (``IndexedReader``), so a tombstone an
earlier version stored with a plain digest is found the same way.

Rows meet these forms only where storage meets the Writer's logical rows: the Writer's row
reads (``Writer.get_row``, ``get_rows``, ``iter_rows``), the indexed pages (``IndexedReader``)
and the offline read root. Each opens a sealed version and restores a tombstone's plain digest
(`open_row`), so every other reader reads the row exactly as it was written. A version is
sealed only by a reseal (``Writer.commit_reseals``), never when it is written: a new version is
its memory's head.

The Writer registers the seal of its workspace when it opens (`register_seal`); a sealed row
read where none is registered is refused (``service_unhealthy``).
"""

from __future__ import annotations

import hashlib
import json
import weakref
from array import array
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.entities import MemorySnapshotV2, is_sealed_statement
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json, integrity_digest
from quotemem.core.statement import statement_digest

if TYPE_CHECKING:
    from quotemem.store.withheld_bytes import WithheldSeal

Row = dict[str, Any]
SealProvider = Callable[[], "WithheldSeal | None"]

SEALED_KINDS: Final = frozenset({"revision", "tombstone"})
"""The kinds whose stored rows may hold a sealed or keyed form."""
_SNAPSHOT_ORDER: Final = tuple(MemorySnapshotV2.model_fields)
_SEALS: weakref.WeakKeyDictionary[object, weakref.WeakMethod[Callable[[], WithheldSeal]]] = (
    weakref.WeakKeyDictionary())


def register_seal(workspace: object, seal: Callable[[], WithheldSeal]) -> None:
    """Register the seal of one workspace's rows: ``seal`` is a bound method of its Writer,
    held weakly, so the registration ends with the Writer or the workspace."""
    _SEALS[workspace] = weakref.WeakMethod(seal)


def registered_seal(workspace: object) -> WithheldSeal | None:
    """The seal registered for ``workspace``, or None."""
    found = _SEALS.get(workspace)
    method = None if found is None else found()
    return None if method is None else method()


def is_sealed_version(row: Mapping[str, Any]) -> bool:
    """Whether a stored revision row holds the sealed form."""
    snapshot = row.get("snapshot")
    return isinstance(snapshot, Mapping) and "sealed" in snapshot


def _version_associated(row: Mapping[str, Any]) -> bytes:
    return canonical_json({
        "v": 1, "purpose": "version-seal", "memory": row["memory_id"],
        "revision": row["object_id"], "version": row["version"],
    }).encode("utf-8")


def _vector_digest(embedding: object) -> str:
    """The digest that binds a sealed version to the vector kept beside it, over the vector's
    values as 8-byte floats (cheaper than its canonical JSON)."""
    if not isinstance(embedding, list):
        raise QuoteMemError("parity_mismatch", "A sealed version holds no vector")
    try:
        packed = array("d", cast(list[float], embedding)).tobytes()
    except TypeError:
        raise QuoteMemError("parity_mismatch", "A sealed version holds no vector") from None
    return hashlib.sha256(packed).hexdigest()


def seal_version(seal: WithheldSeal, row: Mapping[str, Any]) -> Row:
    """The stored form of a revision row with its snapshot sealed (a sealed row as it is).

    The vector stays in the envelope as numbers; the snapshot's other fields, the row's
    ``content_hash`` and the vector's digest are sealed.
    """
    if is_sealed_version(row):
        return dict(row)
    snapshot = cast(Mapping[str, Any], row["snapshot"])
    plain = {key: value for key, value in snapshot.items() if key != "embedding"}
    sealed = {"content_hash": row["content_hash"], "snapshot": plain,
              "vector": _vector_digest(snapshot["embedding"])}
    envelope = {
        "sealed": seal.seal_bytes(_version_associated(row),
                                  canonical_json(sealed).encode("utf-8")),
        "embedding": snapshot["embedding"],
    }
    return {**row, "snapshot": envelope, "content_hash": integrity_digest(envelope)}


def open_version(seal: WithheldSeal, row: Mapping[str, Any]) -> Row:
    """A stored revision row as it was written: its sealed snapshot opened and its
    ``content_hash`` restored (a row that is not sealed comes back as it is).

    Raises:
        QuoteMemError: ``parity_mismatch`` when the envelope fails authentication (edited,
            moved to another version, or sealed under another key) or its vector differs
            from the one sealed with it.
    """
    if not is_sealed_version(row):
        return dict(row)
    envelope = cast(Mapping[str, Any], row["snapshot"])
    opened = json.loads(seal.open_bytes(
        _version_associated(row), cast(Mapping[str, Any], envelope["sealed"]),
        "A sealed version failed authentication"))
    if not isinstance(opened, dict) or set(cast(Row, opened)) != {
            "content_hash", "snapshot", "vector"}:
        raise QuoteMemError("parity_mismatch", "A sealed version holds no snapshot")
    found = cast(Row, opened)
    plain = found["snapshot"]
    if not isinstance(plain, dict) or "embedding" in plain:
        raise QuoteMemError("parity_mismatch", "A sealed version holds no snapshot")
    if _vector_digest(envelope.get("embedding")) != found["vector"]:
        raise QuoteMemError("parity_mismatch", "A sealed version's vector was changed")
    merged = {**cast(Row, plain), "embedding": envelope["embedding"]}
    snapshot = {key: merged[key] for key in _SNAPSHOT_ORDER if key in merged}
    snapshot.update((key, value) for key, value in merged.items() if key not in snapshot)
    return {**row, "snapshot": snapshot, "content_hash": found["content_hash"]}


def encode_row(seal: WithheldSeal, kind: str, row: Row) -> Row:
    """The stored form of a row the Writer writes: a tombstone whose statement is sealed
    stores its digest keyed; every other row is stored as it is."""
    if kind != "tombstone" or not is_sealed_statement(row["statement"], row["statement_digest"]):
        return row
    return {**row, "statement_digest": seal.forgotten_key(row["statement_digest"])}


def open_tombstone_digest(seal: WithheldSeal, row: Row) -> Row:
    """A stored tombstone with its plain digest: recomputed from its opened statement and
    checked against the stored keyed digest, or the stored plain digest (an earlier version's
    form). A tombstone whose statement is not sealed comes back as it is.

    Raises:
        QuoteMemError: ``parity_mismatch`` when the stored digest is neither form.
    """
    stored = row["statement_digest"]
    if not is_sealed_statement(row["statement"], stored):
        return row
    plain = statement_digest(seal.open_statement(row["scope_id"], row["object_id"],
                                                 row["statement"]))
    if stored == plain:
        return row
    if stored != seal.forgotten_key(plain):
        raise QuoteMemError("parity_mismatch", "A tombstone's digest differs from its statement")
    return {**row, "statement_digest": plain}


def open_row(seal: WithheldSeal | SealProvider | None, kind: str, row: Row) -> Row:
    """A stored row of ``kind`` as the Writer wrote it: a sealed version opened, a tombstone
    with its plain digest.

    ``seal`` may be a function giving it; it is called only for a sealed row.

    Raises:
        QuoteMemError: ``service_unhealthy`` for a sealed row and no seal;
            ``parity_mismatch`` when a sealed row fails authentication.
    """
    if kind == "revision":
        if not is_sealed_version(row):
            return row
    elif kind != "tombstone" or "statement_digest" not in row:
        # A page of other columns (an existence probe) holds nothing to open.
        return row
    elif "statement" not in row:
        raise QuoteMemError("service_unhealthy",
                            "A tombstone digest is read only with its statement")
    elif not is_sealed_statement(row["statement"], row["statement_digest"]):
        return row
    found = seal() if callable(seal) else seal
    if found is None:
        raise QuoteMemError("service_unhealthy",
                            "A sealed row was read without the store's key")
    return open_version(found, row) if kind == "revision" else open_tombstone_digest(found, row)
