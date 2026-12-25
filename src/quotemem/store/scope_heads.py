"""Ordered target postings over the durable Item and Revision indexes."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, cast

from quotemem.store.row_cache import (
    MEMBERSHIP_ANY,
    MISSING,
    copy_row,
    membership_family,
    membership_key,
    note_unprovable_read,
    sized_copy,
)

if TYPE_CHECKING:
    from quotemem.store.writer import Writer


class Postings:
    """Scope membership and the positions of heads citing a source or carrying a verdict."""

    def __init__(self, items: tuple[Mapping[str, Any], ...]) -> None:
        self.items = tuple(dict(item) for item in items)
        self.citing: dict[str, list[int]] = {}
        self.verdicts: dict[str, list[int]] = {}

    def add(self, place: int, sources: Iterable[str], verdict: str | None) -> None:
        """Index a head by its stored citations and snapshot verdict."""
        for evidence_id in sources:
            self.citing.setdefault(evidence_id, []).append(place)
        if verdict is not None:
            self.verdicts.setdefault(verdict, []).append(place)


def remember(writer: Writer, epoch: int, scope: tuple[str, str], table: Postings) -> None:
    """Any changed item or head, including a missing revision, retires the postings."""
    proof = [MEMBERSHIP_ANY, membership_family("item"), membership_key("item", ":".join(scope))]
    size = 0
    for item in table.items:
        proof.append(("item", item["object_id"]))
        proof.append(("revision", item["current_revision_id"]))
        size += writer.cover_item(epoch, item)
    for groups in (table.citing, table.verdicts):
        size += sum(256 + len(key) * 4 + len(places) * 40 for key, places in groups.items())
    writer.forget_index().store(("items", *scope), epoch, proof, table, value_bytes=size)


def retrieve(writer: Writer, scope: tuple[str, str]) -> Postings | None:
    """Reuse only a complete, unchanged inventory in MemoryTableRows order."""
    note_unprovable_read()
    value = writer.forget_index().lookup(("items", *scope))
    return None if value is MISSING else cast(Postings, value)


class ForgetReads:
    """Read stored pages only. The caller still applies overlays and readability checks."""

    def __init__(self, writer: Writer) -> None:
        self.writer = writer

    def items(
        self, scope: tuple[str, str], after: str | None, limit: int,
    ) -> list[dict[str, Any]] | None:
        """Slice a proven, unfiltered scope in the same order as its durable index."""
        table = retrieve(self.writer, scope)
        if table is None:
            return None
        start = 0 if after is None else bisect_right(
            table.items, after, key=lambda item: item["object_id"],
        )
        return [dict(item) for item in table.items[start:start + limit]]

    def page(
        self, kind: str, key: Hashable, read: Callable[[], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """Read one page once until a row of its ``kind`` changes: a preview asks for the
        versions, links and names of the same memories in every round of every plan."""
        token, kept = self.writer.forget_page(kind, key)
        if kept is not None:
            note_unprovable_read()
            return [copy_row(row) for row in kept]
        rows = read()
        self.writer.keep_page(token, kind, key, rows)
        return rows

    def headers(
        self, ids: list[str],
        read: Callable[[Iterable[Mapping[str, Any]] | None], dict[str, Any]],
    ) -> dict[str, Any]:
        """Prove one whole IN statement at a time, including any absent rows. ``read`` takes
        the headers from the rows it is given, else from the store."""
        kept = self.writer.scope_messages().kept(self.writer, ids)
        if len(kept) == len(ids):
            return read(kept.values())
        note_unprovable_read()
        index, epoch = self.writer.forget_index(), self.writer.storage_epoch
        key = ("read-headers", *ids)
        found = index.lookup(key)
        if found is not MISSING:
            return copy_row(found)
        result = read(None)
        packed, size = sized_copy(result)
        proof = (("evidence", identifier) for identifier in ids)
        index.store(key, epoch, proof, packed, value_bytes=size)
        return result
