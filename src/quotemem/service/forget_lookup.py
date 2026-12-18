"""Find literal candidates for the forget judge, under one Writer view."""

from __future__ import annotations

from array import array
from collections.abc import Iterator, Sequence
from itertools import batched
from typing import TYPE_CHECKING, Final

from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.recall_agent import SHADOW_PURPOSE
from quotemem.core.written_names import fold
from quotemem.forget_kernel.surfaces import redacted_through
from quotemem.service.forget_evidence import unheld_pieces
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import MAX_PAGE_SIZE, RevisionRows
from quotemem.store.memory_commit import readability
from quotemem.store.row_cache import MEMBERSHIP_ANY, MISSING, membership_family, membership_key

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.store.forget_run import ForgetOwner
    from quotemem.store.writer import Writer


_EVIDENCE: Final = "evidence"


def _grams(text: str) -> set[str]:
    """Index adjacent pairs and single characters so a substring never needs a word break."""
    return set(text) | {text[i:i + 2] for i in range(len(text) - 1)}


class _Postings:
    """Positions in the ordered list of locators, with no text or visibility decisions."""

    def __init__(self, epoch: int) -> None:
        self.epoch = epoch
        self.rows: list[tuple[str, str, str]] = []
        self.positions: dict[str, array[int]] = {}

    def candidates(self, writer: Writer, words: set[str]) -> Iterator[tuple[str, str, str]]:
        """Intersect the shortest lists first. The caller checks every candidate literally."""
        found: set[int] = set()
        for word in words:
            lists = sorted((self.positions.get(writer.bind_content(SHADOW_PURPOSE, gram), ())
                            for gram in _grams(word)), key=len)
            if not lists:
                continue
            hits = set(lists[0])
            for positions in lists[1:]:
                if not hits:
                    break
                hits.intersection_update(positions)
            found.update(hits)
        for position in sorted(found):
            yield self.rows[position]


def _index(owner: ForgetOwner, txn: TxnRows, scope: ScopeV1) -> _Postings:
    """Build once per store epoch. A write of any kind forces a new inventory.

    Only keyed digests and locators enter the Writer's byte-limited memo. Its
    row proofs also retire the index at privacy cleanup. The additional epoch
    test covers insertions and changes to history or scope membership.
    """
    writer = txn.writer
    memo = writer.binding_memo()
    key = ("forget-literals", scope.scope_kind, scope.scope_id)
    cached = memo.lookup(key)
    epoch = writer.storage_epoch
    if cached is not MISSING and isinstance(cached, _Postings) and cached.epoch == epoch:
        return cached

    index = _Postings(epoch)
    digests: dict[str, str] = {}
    proof = [MEMBERSHIP_ANY, membership_family("revision")]
    for family in ("item", _EVIDENCE):
        proof.extend((membership_family(family), membership_key(
            family, f"{scope.scope_kind}:{scope.scope_id}")))

    def add(kind: str, identity: str, source: str, text: str) -> None:
        position = len(index.rows)
        index.rows.append((kind, identity, source))
        for gram in _grams(fold(text)):
            if gram not in digests:
                digests[gram] = writer.bind_content(SHADOW_PURPOSE, gram)
            digest = digests[gram]
            if digest not in index.positions:
                index.positions[digest] = array("I")
            index.positions[digest].append(position)

    for item, head in owner.stored_heads(txn):
        identity = item["object_id"]
        proof.extend((("item", identity), ("revision", head["object_id"])))
        if not head["snapshot"]["statement"]:
            continue
        add("memory", identity, head["object_id"], head["snapshot"]["statement"])
        if head["version"] > 1:
            proof.append(membership_key("revision", identity))
            chain = list(txn.pages(RevisionRows(memory_id=identity)))
            cut = max(redacted_through(chain), (item["history_from"] or 1) - 1)
            for revision in chain:
                source = revision["object_id"]
                proof.append(("revision", source))
                if cut < revision["version"] < head["version"]:
                    add("revision", source, source, revision["snapshot"]["statement"])

    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.evidence_texts(scope, after=after)
        for part in page:
            identity = part["object_id"]
            proof.append(("evidence", identity))
            for piece in unheld_pieces(part):
                add(_EVIDENCE, identity, identity, piece)
        if len(page) < MAX_PAGE_SIZE:
            break
        after = page[-1]["object_id"]
    size = 512 * len(proof) + sum(384 + 8 * len(values) for values in index.positions.values())
    memo.store(key, epoch, proof, index, value_bytes=size + 128 * len(index.rows))
    return index


def readable_hits(
    owner: ForgetOwner, scope: ScopeV1, *, bearer: str | None, words: Sequence[str], now: int,
) -> list[tuple[str, str, str]]:
    """Find candidate (surface, id, text) triples for any folded literal substring.

    Includes past heads and readable earlier revisions above the redaction boundary.
    A message part has no reliable bearer, so retain its unheld pieces for the judge.
    A hit alone proves neither the relation nor the outcome of an erasure.
    """
    wanted = {fold(word) for word in words if word}
    if not wanted:
        return []

    def matches(text: str) -> bool:
        folded = fold(text)
        return any(word in folded for word in wanted)

    hits: list[tuple[str, str, str]] = []
    writer = owner.writer
    txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, "")
    read = readability(txn)
    with writer.write_scope(), writer.reading_revisions():
        index = _index(owner, txn, scope)
        evidence: set[str] = set()
        for batch in batched(index.candidates(writer, wanted), MAX_PAGE_SIZE):
            versions = [(kind, identity, source) for kind, identity, source in batch
                        if kind != _EVIDENCE]
            rows = writer.get_rows("revision", [source for _, _, source in versions])
            for (kind, identity, _), row in zip(versions, rows, strict=True):
                if row is None or not matches(row["snapshot"]["statement"]):
                    continue
                snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
                if bearer and snapshot.entity_id and bearer not in snapshot.anchors:
                    continue
                if read.p_ver(snapshot):
                    hits.append((kind, identity, snapshot.statement))
            evidence.update(identity for kind, identity, _ in batch if kind == _EVIDENCE)
        for identity in sorted(evidence):
            if read.p_src(read.evidence(identity)):
                part = txn.get("evidence", identity)
                if part is not None:
                    hits.extend(("evidence", identity, piece)
                                for piece in unheld_pieces(part) if matches(piece))
    return hits
