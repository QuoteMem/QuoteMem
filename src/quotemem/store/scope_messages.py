"""The messages of a user as the readers of a forget see them, kept while they stand.

A forget looks at every message of its user again and again: for the sentences that tell what
is asked, for the clauses that name a value, for the quotes of each memory and for what is
left. ``ScopeMessages`` keeps what was read of each user of a Writer, and the next reading
takes only the rows that changed since (``Writer.changed_evidence_ids``).

What is kept lives in the process alone and grants nothing. A row is held as it is stored, so
the words a forget withheld stay sealed, and without its vector, which is most of its bytes: a
reader of vectors asks the published root (``StoreReadModel.published_source``). A privacy
step drops the rows that changed (``Writer.release_erased_caches``), so no forgotten word
outlives its row here.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched, chain
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.query import ScopeV1
from quotemem.core.semantic import ScopeKind
from quotemem.store.indexed import EVIDENCE_TEXT_FIELDS, MAX_PAGE_SIZE
from quotemem.store.row_cache import copy_row, note_reads, row_binding_bytes, sized_copy
from quotemem.store.scope_evidence import scope_keys

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

type Row = dict[str, Any]
type _Scope = tuple[str, str]

_VECTOR: Final = "embedding"
_ID_BYTES: Final = 8  # One reference per id in the cursor index.


@dataclass(frozen=True, slots=True)
class _Messages:
    """Every part of one scope by id, in id order, and the bytes they are charged."""

    rows: Mapping[str, Row]
    size: int
    ids: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "ids", tuple(self.rows))

    def forward(self, scope: _Scope, changed: Mapping[str, Row | None]) -> _Messages:
        """This reading with the changed rows of the store in place of those it held."""
        mine = {identity: row for identity, row in changed.items()
                if row is not None and (row["scope_kind"], row["scope_id"]) == scope}
        gone = [identity for identity in changed
                if identity in self.rows and identity not in mine]
        if not mine and not gone:
            return self
        rows, size = dict(self.rows), self.size
        for identity in gone:
            del rows[identity]
        last = next(reversed(rows), "")
        ordered = True
        for identity, row in mine.items():
            del row[_VECTOR]
            ordered = ordered and (identity in rows or identity > last)
            last = max(last, identity)
            # Charged in full, also in place of an older image, to stay inside the budget.
            rows[identity], cost = sized_copy(row)
            size += cost + _ID_BYTES
        return _Messages(rows if ordered else dict(sorted(rows.items())), size)


@dataclass(frozen=True, slots=True)
class _Kept:
    """The scopes read of a Writer at one of its epochs, the one read last at the end."""

    writer: Writer
    epoch: int
    scopes: dict[_Scope, _Messages]

    def forward(self) -> _Kept:
        """These readings at the Writer's epoch, with the rows that changed since read again;
        none of them when nothing tells which did or when most did."""
        writer = self.writer
        epoch = writer.storage_epoch
        if epoch == self.epoch:
            return self
        changed = writer.changed_evidence_ids(self.epoch)
        held = sum(len(messages.rows) for messages in self.scopes.values())
        if changed is None or len(changed) > max(MAX_PAGE_SIZE, held // 2):
            return replace(self, epoch=epoch, scopes={})
        if not changed or not self.scopes:
            return replace(self, epoch=epoch)
        rows = dict(zip(changed, writer.get_rows("evidence", changed), strict=True))
        return replace(self, epoch=epoch, scopes={
            scope: messages.forward(scope, rows) for scope, messages in self.scopes.items()
        }).fitting(0)

    def fitting(self, size: int) -> _Kept:
        """These readings without the ones read longest ago that leave no room for ``size``
        more bytes in ``row_binding_bytes``."""
        room = row_binding_bytes() - size - sum(
            messages.size for messages in self.scopes.values())
        if room >= 0:
            return self
        scopes = dict(self.scopes)
        for scope, messages in self.scopes.items():
            if room >= 0:
                break
            del scopes[scope]
            room += messages.size
        return replace(self, scopes=scopes)

    def with_last(self, scope: _Scope, messages: _Messages) -> _Kept:
        """These readings with this one of ``scope`` as the last."""
        return replace(self, scopes={
            **{other: one for other, one in self.scopes.items() if other != scope},
            scope: messages})


def _plain(kept: Row) -> Row:
    """A kept row as a page gives it. Its remainder vectors are kept packed (`sized_copy`)."""
    return copy_row(kept) if kept["withheld_spans"] else dict(kept)


def _scope(scope: _Scope) -> ScopeV1:
    return ScopeV1(scope_kind=cast(ScopeKind, scope[0]), scope_id=scope[1])


class ScopeMessages:
    """What was last read of the messages of a Writer's users (``Writer.scope_messages``),
    under its mutex.

    The forgets of several users take turns at the Writer, so each user's reading stays while
    all of them fit in ``row_binding_bytes``; the one read longest ago goes first. A scope that
    outgrows this alone is read from the store each time.
    """

    def __init__(self) -> None:
        self._kept: _Kept | None = None
        self._outgrown: set[_Scope] = set()

    def read(self, writer: Writer, scope_kind: str, scope_id: str) -> Iterator[Row]:
        """Every message part of a scope, of every state, in id order, as it is stored and
        without its vector: what a page of the stored rows gives, for reading only.

        Runs inside the caller's write scope, which the iteration must not leave.
        """
        scope = scope_kind, scope_id
        messages = self._of(writer, scope)
        if messages is None:
            return self._stored(writer, scope)
        note_reads(chain(scope_keys(_scope(scope)), (("evidence", key) for key in messages.rows)))
        return map(_plain, messages.rows.values())

    def text_page(
        self, writer: Writer, scope: ScopeV1, after: str | None, limit: int,
    ) -> list[Row] | None:
        """Project a page of a complete, unchanged reading, or defer to the store."""
        kept = self._standing(writer)
        key = scope.scope_kind, scope.scope_id
        if kept is None or (messages := kept.scopes.get(key)) is None:
            return None
        start = 0 if after is None else bisect_right(messages.ids, after)
        ids = messages.ids[start:start + limit]
        note_reads(chain(scope_keys(scope), (("evidence", identity) for identity in ids)))
        return [copy_row({name: messages.rows[identity][name] for name in EVIDENCE_TEXT_FIELDS})
                for identity in ids]

    def hold(self, writer: Writer, scope: _Scope) -> None:
        """Read a scope whose parts are about to be read one after another, unless it is kept
        or is too large to keep, inside the caller's write scope."""
        if self._of(writer, scope) is None and scope not in self._outgrown:
            for _ in self._stored(writer, scope):
                pass

    def rows(self, writer: Writer, evidence_ids: Sequence[str]) -> list[Row | None]:
        """Each named part as it is stored, without its vector, for reading only; None for a
        part the store does not hold."""
        found = self.kept(writer, evidence_ids)
        missing = (key for key in dict.fromkeys(evidence_ids) if key not in found)
        for page in batched(missing, MAX_PAGE_SIZE):
            for key, row in zip(page, writer.get_rows("evidence", page), strict=True):
                if row is not None:
                    del row[_VECTOR]
                    found[key] = row
        return [found.get(key) for key in evidence_ids]

    def kept(self, writer: Writer, evidence_ids: Sequence[str]) -> dict[str, Row]:
        """Those of the named parts that are kept, as `rows` gives them."""
        kept = self._standing(writer)
        found: dict[str, Row] = {}
        for messages in () if kept is None else reversed(kept.scopes.values()):
            found |= {key: _plain(messages.rows[key]) for key in evidence_ids
                      if key in messages.rows}
            if len(found) == len(evidence_ids):
                break
        note_reads(("evidence", key) for key in found)
        return found

    def release_stale(self) -> None:
        """Drop every row that changed since the kept readings read it."""
        kept = self._kept
        if kept is None or kept.epoch == kept.writer.storage_epoch:
            return
        changed = kept.writer.changed_evidence_ids(kept.epoch)
        if changed is None:
            self._kept = None
        elif changed:
            gone = set(changed)
            self._kept = replace(kept, scopes={scope: replace(messages, rows={
                key: row for key, row in messages.rows.items() if key not in gone})
                for scope, messages in kept.scopes.items()})

    def _of(self, writer: Writer, scope: _Scope) -> _Messages | None:
        """The kept reading of a scope, which is then the last one read."""
        kept = self._standing(writer)
        messages = None if kept is None else kept.scopes.get(scope)
        if kept is not None and messages is not None and next(reversed(kept.scopes)) != scope:
            self._kept = kept.with_last(scope, messages)
        return messages

    def _standing(self, writer: Writer) -> _Kept | None:
        """The kept readings as the Writer's rows are now. Only the thread that holds the Writer
        can move them, since no row changes under it; any other one may use them while no
        message changed."""
        kept = self._kept
        if kept is None or kept.writer is not writer:
            return None
        if kept.epoch != writer.storage_epoch:
            if not writer.mutex._is_owned():  # pyright: ignore[reportPrivateUsage]
                return None if writer.evidence_changed_since(kept.epoch) else kept
            kept = self._kept = kept.forward()
        return kept

    def _stored(self, writer: Writer, scope: _Scope) -> Iterator[Row]:
        """Page the scope, and keep the reading once every row of it was read."""
        reader, epoch, budget = writer.indexed_reader(), writer.storage_epoch, row_binding_bytes()
        shared: dict[str, str] = {}
        saved: dict[str, Row] = {}
        size, after = 0, cast("str | None", None)
        while True:
            page = reader.evidence_parts(_scope(scope), writer.tenant_id, after=after)
            for row in page:
                if size <= budget:
                    # Most fields of a message repeat those of the one before it.
                    saved[row["object_id"]], cost = sized_copy({
                        key: shared.setdefault(value, value) if type(value) is str
                        and key != "text" else value for key, value in row.items()})
                    size += cost + _ID_BYTES
                    if size > budget:
                        self._outgrown.add(scope)
                        saved.clear()
                yield row
            if self._kept is not None and size <= budget:
                self._kept = self._kept.fitting(size)
            if len(page) < MAX_PAGE_SIZE:
                break
            after = page[-1]["object_id"]
        if size <= budget and writer.storage_epoch == epoch:
            self._outgrown.discard(scope)
            self._kept = (self._standing(writer) or _Kept(writer, epoch, {})).with_last(
                scope, _Messages(saved, size))
