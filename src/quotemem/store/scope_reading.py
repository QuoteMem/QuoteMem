"""One user's memories as the readers of a forget see them, kept while they stand.

A forget looks at every memory of its user again and again: for each target, in each round of
a preview, in each check of a confirmation, on each page of a selection. ``ScopeReading`` holds
the items, their heads and what follows from each of them, each derived once at its first use.
``ScopeReadings`` keeps the last reading of a Writer, and the next one takes over every row the
Writer proves unchanged and what was derived of it (``Writer.changed_item_ids``,
``is_borrow_unchanged``, ``changed_evidence_ids``).

What is kept lives in the process alone and grants nothing. A row that changed takes everything
derived of it along, and a privacy step drops it at once (``Writer.release_erased_caches``), so
no forgotten word outlives its row here. A readable test depends on the time: its answers are
kept only for the span of time in which no Evidence expires.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from copy import copy
from typing import TYPE_CHECKING, Final, cast
from weakref import WeakMethod

from quotemem.core.entities import LinkType, MemorySnapshotV2
from quotemem.core.readability import EvidenceHeader, Readability
from quotemem.core.semantic import ScopeKind
from quotemem.core.snapshot_memo import decoded_snapshot
from quotemem.store.entity_ops import Row, TxnRows
from quotemem.store.forget_admission import carried_words, ended_words, naming_words
from quotemem.store.indexed import MAX_PAGE_SIZE, MemoryTableRows
from quotemem.store.memory_commit import read_headers, readability
from quotemem.store.row_cache import MISSING, note_unprovable_read
from quotemem.store.scope_heads import Postings, remember, retrieve

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

type PublishedHead = Callable[[str], tuple[str, str, str] | None]
"""The revision id, content hash and canonical snapshot text of the head the published root
carries for a memory id (``StoreReadModel.published_head``); None without one."""

type _Table = dict[object, object]
"""What was derived of one memory, or of the whole scope, by the function that derived it."""

_ALWAYS: Final = (-math.inf, math.inf)


def _snapshot(reading: ScopeReading, place: int) -> MemorySnapshotV2:
    head = reading.heads[place]
    assert head is not None
    return reading.decoded(head)


def _carried(reading: ScopeReading, place: int) -> frozenset[str] | None:
    head = reading.heads[place]
    assert head is not None
    snapshot = head["snapshot"]
    statement, keywords = snapshot.get("statement"), snapshot.get("keywords")
    return None if statement is None or keywords is None else carried_words(statement, keywords)


def _ended(reading: ScopeReading, place: int) -> frozenset[str]:
    return ended_words(reading.snapshot(place).statement)


class ScopeReading:
    """One scope's memories as a transaction that writes nothing reads them, read once.

    It pages the scope once and holds, by place in page order, each item and its head as the
    transaction reads it, the places of the heads citing each Evidence row and of those carrying
    each verdict. The rest is read the first time it is asked:

    - `fact`: what follows from a head alone, such as its snapshot. It goes with the head.
    - `sourced`: what follows from a head and the Evidence it cites. A change of one of those
      rows ends it.
    - `whole`, `told`, the revisions and the links: what follows from any row of the scope. A
      change of any row of the store ends it.

    The readers keep every test they made of each row, and only skip the rows that cannot pass
    one (a head citing none of the withheld Evidence), so each reads what a page of the stored
    rows gives. ``ScopeReadings`` keeps the reading while the transaction writes nothing and the
    stored rows stay as they were (``Writer.storage_epoch``).
    """

    __slots__ = ("_carriers", "_citing", "_enders", "_facts", "_headers", "_links_of",
                 "_links_to", "_places", "_published", "_readable", "_reads", "_revisions",
                 "_sourced", "_span", "_stored", "_token", "_told", "_txn", "_verdicts", "_whole",
                 "epoch", "heads", "items", "scope")

    def __init__(self, txn: TxnRows, items: Iterable[Row], scope: tuple[str, str],
                 previous: ScopeReading | None = None,
                 published: PublishedHead | None = None) -> None:
        self._txn = txn
        # A reader without an owner reads the root the last one named. The Writer keeps this
        # reading, and takes another root only when nothing keeps its first (``StoreReadModel``).
        self._published: WeakMethod[PublishedHead] | None = (
            WeakMethod(published) if published is not None else
            None if previous is None else previous._published)
        self.scope = scope
        self.epoch = txn.writer.storage_epoch
        # A thread of a forget has a token that every item and revision mutation replaces.
        self._token = txn.writer.head_token()
        self._stored = not (txn.written or txn.deleted)
        self._reads: Readability | None = None
        self._headers: dict[str, EvidenceHeader | None] = {}
        self._readable: tuple[int, ...] | None = None
        self._span: tuple[float, float] = _ALWAYS
        self._whole: _Table = {}
        self._told: dict[int, MemorySnapshotV2] = {}
        self._revisions: dict[str, list[Row]] = {}
        self._links_of: dict[str, list[Row]] = {}
        self._links_to: dict[tuple[str, str], list[Row]] = {}
        # The places by a word: of the keywords of a head, and of what it tells as ended.
        self._carriers: list[tuple[dict[str, list[int]], tuple[int, ...]]] = []
        self._enders: list[dict[str, list[int]]] = []
        self._places: dict[str, int] = {}
        if previous is not None and (previous.scope != scope or not self._stored
                                     or not previous._stored
                                     or previous._txn.writer is not txn.writer):
            previous = None
        if previous is not None and previous.heads_stand(txn):
            self.items, self.heads = previous.items, previous.heads
            self._citing, self._verdicts = previous._citing, previous._verdicts
            self._carriers, self._enders = previous._carriers, previous._enders
            self._places, self._facts = previous._places, previous._facts
            self._sourced = previous._sourced
            self._follow(previous)
            return
        table = retrieve(txn.writer, scope) if self._stored else None
        if table is not None:
            self.items = tuple(dict(row) for row in table.items)
        else:
            advanced = None if previous is None else self._advanced(previous)
            self.items = tuple(items) if advanced is None else advanced
        self._facts: tuple[_Table, ...] = tuple({} for _ in self.items)
        self._sourced: tuple[_Table, ...] = tuple({} for _ in self.items)
        self.heads = tuple(self._heads(previous))
        if table is None:
            table = Postings(self.items)
            for place, head in enumerate(self.heads):
                if head is not None:
                    table.add(place, head.get("evidence_ids", ()),
                              head["snapshot"].get("verdict_ref"))
            if self._stored:
                remember(txn.writer, self.epoch, scope, table)
        self._citing = table.citing
        self._verdicts = table.verdicts
        if previous is not None:
            self._follow(previous)

    @property
    def writer(self) -> Writer:
        """The single Writer whose rows this reads."""
        return self._txn.writer

    def _follow(self, previous: ScopeReading) -> None:
        """Take over what was read of the Evidence rows ``previous`` cites, but of those that
        changed since, and, when no row of the store changed, what was read of the scope."""
        changed = self._txn.writer.changed_evidence_ids(previous.epoch)
        if changed is None:
            self._sourced = tuple({} for _ in self.items)
            return
        ended = set(self.citing(changed))
        if ended:
            self._sourced = tuple({} if place in ended else table
                                  for place, table in enumerate(self._sourced))
        if self.heads is previous.heads and not changed:
            self._headers = previous._headers
            low, high = previous._span
            if previous._readable is not None and low <= self._txn.now < high:
                self._readable, self._span = previous._readable, previous._span
                if previous.epoch == self.epoch:
                    self._whole = previous._whole
        else:
            gone = set(changed)
            self._headers = {identity: header for identity, header in previous._headers.items()
                             if identity not in gone}
        if previous.epoch == self.epoch:
            self._told, self._revisions = previous._told, previous._revisions
            self._links_of, self._links_to = previous._links_of, previous._links_to

    def _advanced(self, previous: ScopeReading) -> tuple[Row, ...] | None:
        """The scope's items now, from those ``previous`` read and the Items written or
        deleted since, read one by one, in page order; None when only a page can tell.

        A forget deletes or rewrites a handful of memories, and the scope was paged whole
        again after each of them: a selection of thirty memories paged it more than sixty
        times. Every mutation of an Item names its row, a new one included, and the row
        cache journals the names (``Writer.changed_item_ids``), as it does for the Evidence
        headers of a scope (``quotemem.store.scope_evidence``). So the items ``previous``
        read, with each named row read again and placed, left out when it is gone or in
        another scope, are what a page started at this reading's epoch returns. Without an
        earlier reading of this scope by a forget, after a full retirement or once the
        journal forgot ``previous``'s epoch, nothing proves that, and the caller pages.
        """
        txn = self._txn
        changed = txn.writer.changed_item_ids(previous.epoch)
        if changed is None or len(changed) >= len(previous.items):
            return None
        if not changed:
            return tuple(dict(item) for item in previous.items)
        rows = {item["object_id"]: item for item in previous.items}
        for identity, row in zip(changed, txn.writer.get_rows("item", list(changed)),
                                 strict=True):
            if row is not None and (row["scope_kind"], row["scope_id"]) == self.scope:
                rows[identity] = row
            else:
                rows.pop(identity, None)
        return tuple(dict(rows[identity]) for identity in sorted(rows))

    def _heads(self, previous: ScopeReading | None) -> Iterator[Row | None]:
        """Rejoin freshly paged items to unchanged revisions across prepares and writes.

        A new item can appear anywhere and an old one can select a different revision.
        Only the revision id identifies the borrowed row, and only a positive Writer
        proof for that id since before the original read lets us reuse it, with what was
        derived of it. Every other head is read again, including a missing row.
        """
        txn = self._txn
        if previous is None:
            for _, head in txn.heads(self.items):
                yield head
            return
        positions = {item["current_revision_id"]: i for i, item in enumerate(previous.items)}
        for offset in range(0, len(self.items), MAX_PAGE_SIZE):
            batch = self.items[offset:offset + MAX_PAGE_SIZE]
            held = previous.unchanged([item["current_revision_id"] for item in batch
                                       if item["current_revision_id"] in positions])
            missing = txn.heads(item for item in batch
                                if item["current_revision_id"] not in held)
            for place, item in enumerate(batch, offset):
                if item["current_revision_id"] not in held:
                    yield next(missing)[1]
                    continue
                old = positions[item["current_revision_id"]]
                self._facts[place].update(previous._facts[old])
                self._sourced[place].update(previous._sourced[old])
                yield previous.heads[old]

    def unchanged(self, revisions: list[str]) -> Set[str]:
        """Those of the revisions this reading read that the Writer proves unchanged since. A
        few that changed are found by halves, not by asking of each."""
        writer, epoch = self._txn.writer, self.epoch
        held: set[str] = set()
        asked = [revisions] if writer.is_borrow_unchanged((), epoch) else []
        while asked:
            part = asked.pop()
            if writer.is_borrow_unchanged((("revision", identity) for identity in part), epoch):
                held.update(part)
            elif (half := len(part) // 2):
                asked += part[:half], part[half:]
        return held

    def released(self) -> ScopeReading | None:
        """This reading without the rows that changed since it was read and all that was derived
        of them; None when nothing tells which did. Only a later reading of the scope may
        follow it."""
        writer = self._txn.writer
        if writer.storage_epoch == self.epoch:
            return self
        items, evidence = (writer.changed_item_ids(self.epoch),
                           writer.changed_evidence_ids(self.epoch))
        if not self._stored or items is None or evidence is None:
            return None
        gone, changed, cited = set(items), set(evidence), set(self.citing(evidence))
        places = [place for place, item in enumerate(self.items)
                  if item["object_id"] not in gone]
        # An item stays without a head that changed under it: the next reading reads it again.
        held = self.unchanged([item["current_revision_id"] for item in self.items])
        stands = {place for place in places if self.items[place]["current_revision_id"] in held}
        uncited = stands - cited
        kept, txn = copy(self), self._txn
        # The transaction may hold rows it wrote since.
        kept._txn = TxnRows(writer, txn.scope_kind, txn.scope_id, 0, txn.now, "")
        kept._token = kept._reads = None
        kept.items = tuple(self.items[place] for place in places)
        kept.heads = tuple(self.heads[place] if place in stands else None for place in places)
        kept._facts = tuple(self._facts[place] if place in stands else {} for place in places)
        kept._sourced = tuple(self._sourced[place] if place in uncited else {}
                              for place in places)
        kept._citing, kept._verdicts, kept._places = {}, {}, {}
        kept._headers = {identity: header for identity, header in self._headers.items()
                         if identity not in changed}
        kept._carriers, kept._enders, kept._readable = [], [], None
        kept._whole, kept._told, kept._revisions = {}, {}, {}
        kept._links_of, kept._links_to = {}, {}
        return kept

    def citing(self, evidence: Iterable[str]) -> list[int]:
        """The places of the heads citing any of ``evidence``, in page order."""
        return sorted({place for evidence_id in evidence
                       for place in self._citing.get(evidence_id, ())})

    def carrying(self, verdicts: Iterable[str]) -> list[int]:
        """The places of the heads whose snapshot carries any of ``verdicts``, in page order."""
        return sorted({place for verdict in verdicts for place in self._verdicts.get(verdict, ())})

    def everywhere(self) -> range:
        """Every place, in page order."""
        return range(len(self.items))

    def place(self, memory_id: str) -> int | None:
        """The place of a memory; None for one that is not of the scope or has no head."""
        if not self._places:
            self._places.update((item["object_id"], place)
                                for place, item in enumerate(self.items))
        place = self._places.get(memory_id)
        return None if place is None or self.heads[place] is None else place

    def fact[T](self, place: int, read: Callable[[ScopeReading, int], T]) -> T:
        """What ``read`` derives of the head at ``place`` alone, which must exist."""
        return _once(self._facts[place], read, self, place)

    def sourced[T](self, places: Sequence[int],
                   read: Callable[[ScopeReading, Sequence[int]], Iterable[T]]) -> list[T]:
        """What ``read`` derives of the head at each of ``places``, which must exist, and of the
        Evidence rows it cites, whatever the time. It is given those not derived yet together,
        and answers them in order."""
        missing = [place for place in places if read not in self._sourced[place]]
        if missing:
            for place, value in zip(missing, read(self, missing), strict=True):
                self._sourced[place][read] = value
        return [cast(T, self._sourced[place][read]) for place in places]

    def whole[T](self, read: Callable[[ScopeReading], T]) -> T:
        """What ``read`` derives of the scope as the transaction reads it at its moment."""
        self.readable_places()  # Names the span of time the answer holds for.
        return _once(self._whole, read, self)

    def carried(self, place: int) -> frozenset[str] | None:
        """The words the keywords of the head at ``place``, which must exist, carry beyond
        its own statement (``carried_words``); None for a head without a statement or keywords
        to read."""
        return self.fact(place, _carried)

    def dependable(self, evidence: Iterable[str], words: Set[str]) -> list[int]:
        """The places of the heads that can depend on a forget withholding ``evidence``
        whose statements can forbid ``words`` (``forbidden_words``), in page order: the heads
        citing that Evidence, those whose keywords carry one of the words beyond their own
        statement, and any head that could not be read. No other head cites what the forget
        withholds or drops a keyword for what it forgets."""
        if not self._carriers:
            by_word: dict[str, list[int]] = {}
            opaque: list[int] = []
            for place, head in enumerate(self.heads):
                if head is None:
                    continue
                carried = self.carried(place)
                if carried is None:
                    opaque.append(place)
                for word in carried or ():
                    by_word.setdefault(word, []).append(place)
            self._carriers.append((by_word, tuple(opaque)))
        carriers, unread = self._carriers[0]
        found = set(unread)
        for evidence_id in evidence:
            found.update(self._citing.get(evidence_id, ()))
        for word in words:
            found.update(carriers.get(word, ()))
        return sorted(found)

    def naming(self, values: Iterable[str]) -> list[int]:
        """The places of the heads whose statement can name a value of ``values`` as one it
        replaced, ended or denied, in page order: those that tell a word of one of them as
        ended (``ended_words``). ``names_replaced``, asked without failing closed, finds no
        other, and the caller asks it."""
        if not self._enders:
            by_word: dict[str, list[int]] = {}
            for place, head in enumerate(self.heads):
                for word in () if head is None else self.fact(place, _ended):
                    by_word.setdefault(word, []).append(place)
            self._enders.append(by_word)
        return sorted({place for value in values for word in naming_words(value)
                       for place in self._enders[0].get(word, ())})

    def snapshot(self, place: int) -> MemorySnapshotV2:
        """The snapshot of the head at ``place``, which must exist."""
        return self.fact(place, _snapshot)

    def told(self, place: int) -> MemorySnapshotV2:
        """The snapshot at ``place`` with the names its own Add gave (``named_as_told``)."""
        found = self._told.get(place)
        if found is None:
            head = self.heads[place]
            assert head is not None
            found = self._told[place] = self._txn.named_as_told(head, self.snapshot(place))
        return found

    def decoded(self, head: Row) -> MemorySnapshotV2:
        """A head's snapshot, decoded once per process.

        The read model proves every head's canonical text against its content hash when the
        store opens and at each commit, and every Search and Add view shares that one
        decoding (``snapshot_memo.decoded_snapshot``). A forget validated each head a second
        time from its row: the first forget of a process over 18,000 memories spent a sixth
        of its prepare there. The content hash is the integrity digest of the snapshot
        (``RevisionRowV2``), so when the published root carries this very revision with this
        very hash (`PublishedHead`), its text decodes to the snapshot the row holds and the
        shared decoding is returned. A head the transaction wrote, an erased or rewritten
        revision, a root that lags and a store without a published root all answer with
        another revision or hash, or with none: the row is validated as before.
        """
        published = None if self._published is None else self._published()
        kept = None if published is None else published(head["memory_id"])
        if kept is not None and kept[:2] == (head["object_id"], head["content_hash"]):
            return decoded_snapshot(kept[2])
        return MemorySnapshotV2.model_validate(head["snapshot"])

    def reads(self) -> Readability:
        """The readable tests at the transaction's moment.

        The headers of the Evidence the scope's heads cite are read together, once, and each
        stays until its row changes. A part no head cites takes the usual point read.
        """
        if self._reads is None:
            if self._stored:
                self.writer.scope_messages().hold(self.writer, self.scope)
                self._headers.update(read_headers(self._txn.writer, [
                    identity for identity in self._citing if identity not in self._headers]))
            self._reads = readability(self._txn, headers=self._headers)
        return self._reads

    def readable_places(self) -> tuple[int, ...]:
        """The places of the heads the transaction may read (``Readability.p_ver``) at its
        moment, in page order. The answer stands until an Evidence row changes or expires."""
        if self._readable is None:
            read, now = self.reads(), self._txn.now
            self._readable = tuple(place for place, head in enumerate(self.heads)
                                   if head is not None and read.p_ver(self.snapshot(place)))
            ends = [header.expires_at for header in self._headers.values()
                    if header is not None and header.expires_at is not None]
            self._span = (max((end for end in ends if end <= now), default=-math.inf),
                          min((end for end in ends if end > now), default=math.inf))
        return self._readable

    def readable(self, place: int) -> bool:
        """Whether the head at ``place`` may be read at the transaction's moment."""
        return self.reads().p_ver(self.snapshot(place))

    def revisions(self, memory_id: str, read: Callable[[], list[Row]]) -> list[Row]:
        """A memory's revisions, read by ``read`` the first time."""
        found = self._revisions.get(memory_id)
        if found is None:
            found = self._revisions[memory_id] = read()
        return list(found)

    def links_of(self, revision_id: str) -> list[Row]:
        """Every link a revision carries (``TxnRows.links_of``)."""
        found = self._links_of.get(revision_id)
        if found is None:
            found = self._links_of[revision_id] = self._txn.links_of(revision_id)
        return list(found)

    def links_to(self, link_type: LinkType, target_key: str) -> list[Row]:
        """Every link of one type targeting one key (``TxnRows.links_to``)."""
        found = self._links_to.get((link_type, target_key))
        if found is None:
            found = self._links_to[(link_type, target_key)] = self._txn.links_to(
                link_type, target_key)
        return list(found)

    def heads_stand(self, txn: TxnRows) -> bool:
        """Whether no item and no revision changed since this reading, as far as one look
        tells: another thread or a later request than its own sees only that no row did."""
        token = txn.writer.head_token()
        return self.epoch == txn.writer.storage_epoch or (
            token is not None and token is self._token)

    def stands(self, txn: TxnRows) -> bool:
        """Whether this is what ``txn`` reads now: its own reading, while it writes nothing and
        the stored rows stay."""
        return (self._txn is txn and self.epoch == txn.writer.storage_epoch
                and not (txn.written or txn.deleted))


def _once[T](table: _Table, read: Callable[..., T], *given: object) -> T:
    found = table.get(read, MISSING)
    if found is MISSING:
        found = table[read] = read(*given)
    return cast(T, found)


class ScopeReadings:
    """The last reading of a Writer's memories (``Writer.scope_readings``), under its mutex.

    One reading is kept: a store of one user has no other scope, and a large one is the size of
    its rows.
    """

    def __init__(self) -> None:
        self._last: ScopeReading | None = None

    def of(self, txn: TxnRows, scope: tuple[str, str] | None = None,
           published: PublishedHead | None = None) -> ScopeReading:
        """The reading of a scope (``txn``'s by default) as ``txn`` reads it.

        A prepare's preview plans every target in every round over one transaction that writes
        nothing, and so does a confirmation's withhold: such a transaction reads one
        `ScopeReading` while the store's rows stay as they were read. A transaction that
        writes reads the scope afresh at each call."""
        note_unprovable_read()  # A record of what was read cannot name what was kept.
        own = (txn.scope_kind, txn.scope_id)
        where = own if scope is None else scope
        kept = self.standing(txn)
        if kept is not None and kept.scope == where:
            return kept
        writer, epoch = txn.writer, txn.writer.storage_epoch
        reading = ScopeReading(
            txn, txn.pages(MemoryTableRows(scope_kind=cast(ScopeKind, where[0]),
                                           scope_id=where[1])),
            where, self._last, published)
        if where == own and not (txn.written or txn.deleted) and writer.storage_epoch == epoch:
            self._last = reading
        return reading

    def standing(self, txn: TxnRows) -> ScopeReading | None:
        """The reading ``txn`` made, while it writes nothing and the stored rows stay."""
        return self._last if self._last is not None and self._last.stands(txn) else None

    def made(self, txn: TxnRows) -> bool:
        """Whether the scope of ``txn`` was read and none of its memories changed since: reading
        it again costs nothing."""
        return (self._last is not None and self._last.scope == (txn.scope_kind, txn.scope_id)
                and self._last.heads_stand(txn))

    def release_stale(self) -> None:
        """Drop every row that changed since the kept reading read it."""
        if self._last is not None:
            self._last = self._last.released()
