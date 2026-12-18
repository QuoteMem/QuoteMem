"""The list of a forget a person confirms exactly as it was shown.

A selection by ID, a group and a long statement series show whole rows before anything is
written, so no vote is taken: the confirmation is the person's answer. One stored request
record holds the rows as they were shown and the source bytes the preview named, and every
forget of the confirmation is admitted under a list that record makes (``core.forget_consent``).
A route names a subset of its rows; it can never add one.

Rows are numbered one by one, so a row an earlier member took does not hold back the others,
and a restart after some members reads the same record.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, Final, Literal

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import (
    MAX_CONSENT_ITEMS,
    PART_REWORD,
    PART_WHOLE,
    ConsentV1,
    ItemRef,
)
from quotemem.core.statement import statement_digest
from quotemem.forget.request_record import (
    DONE,
    FAILED,
    READ,
    SENTENCE_ONLY,
    AdminFacts,
    ForgetRequestV1,
    ParsedRequest,
    QuestionV1,
    SaidV1,
    UnitV1,
)
from quotemem.forget.told_beside import told_beside
from quotemem.store.forget_request import ForgetRequests, drawn, own_words

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.store.writer import Writer

_REF_PURPOSE: Final = "forget-preview"
PAGE_ROWS: Final = MAX_CONSENT_ITEMS // 2
"""The most rows one record shows; a longer selection has several records."""


ACCEPTED_MS: Final = 30 * 24 * 60 * 60 * 1000
"""How long a confirmed list holds while its forgets have not ended."""


@dataclass(frozen=True, slots=True)
class ShownRow:
    """One memory of a preview at the revision it showed: it goes, or it reads ``after``."""

    memory_id: str
    revision_id: str
    statement: str = field(repr=False)
    after: str | None = field(default=None, repr=False)

    def unit(self, n: int) -> UnitV1:
        return UnitV1(
            n=n, change=PART_WHOLE if self.after is None else PART_REWORD,
            item=ItemRef(
                memory_id=self.memory_id, revision_id=self.revision_id,
                part=PART_WHOLE if self.after is None else PART_REWORD,
                after_digest=None if self.after is None else statement_digest(self.after)),
            now=self.statement, after=self.after, statement_digest=statement_digest(self.statement))


class Previews:
    """The records of the previews of one workspace."""

    def __init__(self, writer: Writer, clock: Callable[[], int]) -> None:
        self._writer, self._clock = writer, clock
        self._records = ForgetRequests(writer, clock)

    def show(
        self, scope: ScopeV1, grant: PrincipalGrant, *, key: str, rows: Sequence[ShownRow],
        sources: Sequence[QuoteSpanV1], expires: int, tells: Iterable[ItemRef] = (),
    ) -> str:
        """Record what one preview shows; the record's id.

        ``key`` names the selection: it stands for both the conversation and the turn of the
        record, so a preview never ends a question that waits in a chat, and preparing the
        same selection again finds the same record. ``tells`` are the memories that stay and
        still tell what goes; the answer names them.

        Raises:
            QuoteMemError: ``budget_exceeded`` for more rows than one list can name.
        """
        if len(rows) >= MAX_CONSENT_ITEMS:
            raise QuoteMemError("budget_exceeded", "Select fewer memories at once")
        units = [row.unit(n) for n, row in enumerate(rows, 1)]
        if sources:
            # The bytes belong to the selection and to no single row: they stay on the list
            # when the row that quoted them has gone.
            units.append(UnitV1(
                n=len(units) + 1, item=None, change=SENTENCE_ONLY,
                statement_digest=statement_digest(key),
                sources=tuple(dict.fromkeys(sources))))
        record = self._records.open_request(
            scope, SaidV1(route="console", role="direct"), "", ParsedRequest(),
            principal=grant.principal_id, session=key, turn=key)
        found = self._records.load(scope, record)
        if found is not None and found.state != READ:
            return record
        self._records.close_units(scope, record, units, tuple(tells))
        self._records.ask(scope, record, QuestionV1(
            ref=self._writer.bind_content(_REF_PURPOSE, [scope.scope_id, key]), turn=key,
            shown=(tuple(unit.n for unit in units),), asked_at=self._clock(),
            expires_at=expires, waits_in_chat=False, preview=True))
        return record

    def pages(
        self, scope: ScopeV1, grant: PrincipalGrant, *, key: str, rows: Sequence[ShownRow],
        expires: int,
    ) -> list[str]:
        """`show` for a selection of any length: one record per ``PAGE_ROWS`` rows, in order."""
        return [self.show(scope, grant, key=f"{key}:{n}", rows=page, sources=(),
                          expires=expires)
                for n, page in enumerate(batched(rows, PAGE_ROWS))]

    def accept(self, scope: ScopeV1, record: str, turn: str) -> None:
        """The person confirmed what the record showed; the same again for a resend.

        A long selection runs for hours and goes on after a restart: its list holds until the
        route ends the record.
        """
        found = self._records.load(scope, record)
        if found is not None and found.live and found.question is not None and (
                not found.question.preview and found.answer is not None
                and found.answer.numbers):
            return  # The person picked the line itself: that answer is the confirmation.
        self._records.confirm(scope, record, turn, until=self._clock() + ACCEPTED_MS)

    def consent(self, scope: ScopeV1, record: str,
                memory_ids: Collection[str] | None = None) -> ConsentV1:
        """The list of the confirmed rows (``memory_ids``, else all of them) that the store
        still holds as they were shown, with the bytes the preview named.

        A row that went or changed since is left out: it holds back no other row, and a
        forget that needs it is refused by the admission.

        Raises:
            QuoteMemError: ``operation_conflict`` when the preview was not confirmed or has
                ended; ``consent_exceeded`` for a memory it did not show.
        """
        found = self._records.load(scope, record)
        if found is None:
            raise QuoteMemError("operation_conflict", "Prepare the selection again")
        # A record of votes holds more rows than the line the person confirmed.
        chosen = {unit.n for unit in found.units} if found.answer is None else set(
            found.answer.numbers)
        rows = {unit.item.memory_id: unit for unit in found.units
                if unit.item is not None and unit.n in chosen}
        if memory_ids is not None and not set(memory_ids) <= rows.keys():
            raise QuoteMemError("consent_exceeded", "The preview did not show this memory")
        keys = sorted(rows)
        items = {key: item for key, item in zip(
            keys, self._writer.get_rows("item", keys), strict=True) if item is not None}
        heads = self._writer.get_rows(
            "revision", [str(item["current_revision_id"]) for item in items.values()])
        shown = {key for key, head in zip(items, heads, strict=True) if head is not None
                 and head["snapshot"]["statement_digest"] == rows[key].statement_digest}
        # Rows shown as one line go together: when one of them went or changed, the number
        # is spent, and what is left of it stays.
        spent = {unit.n for key, unit in rows.items() if key not in shown}
        wanted = rows if memory_ids is None else set(memory_ids)
        return self._records.consent(scope, record, list(dict.fromkeys([
            *(rows[key].n for key in keys if key in wanted and rows[key].n not in spent),
            *(unit.n for unit in found.units if unit.item is None and unit.n in chosen)])))

    def drawn(self, scope: ScopeV1, record: str) -> tuple[ItemRef, ...]:
        """The memories the confirmed list took along with a sentence (`forget_request.drawn`)."""
        found = self._records.load(scope, record)
        return () if found is None else drawn(found)

    def asked_beside(self, scope: ScopeV1, record: str) -> tuple[UnitV1, ...]:
        """What the request reached and the confirmed list does not hold (`told_beside`): it
        stays, so the answer has to name it."""
        found = self._records.load(scope, record)
        if found is None or found.answer is None:
            return ()
        return told_beside(found.units, set(found.answer.numbers))

    def own_words(self, scope: ScopeV1, record: str) -> tuple[QuoteSpanV1, ...]:
        """Where a stored message asks for what the preview takes: these bytes go with it."""
        found = self._records.load(scope, record)
        return () if found is None else own_words(self._writer, found)

    def changes_by(self, scope: ScopeV1, record: str) -> tuple[tuple[str, ...], list[QuoteSpanV1]]:
        """The memories the request reworded and sentences it withheld, apart from its own words."""
        found = self._records.load(scope, record)
        if found is None or found.changed is None:
            return (), []
        own = own_words(self._writer, found)
        return found.changed.reworded, [span for span in found.changed.withheld if not any(
            span.evidence_id == words.evidence_id and words.byte_start <= span.byte_start
            and span.byte_end <= words.byte_end for words in own)]

    def voted(self, scope: ScopeV1, record: str) -> ForgetRequestV1 | None:
        """The record of a list, while it still holds its units and their votes."""
        found = self._records.load(scope, record)
        return found if found is not None and found.live else None

    def administer(self, scope: ScopeV1, kind: Literal["conversation"],
                   facts: Iterable[AdminFacts]) -> list[ConsentV1]:
        """The store's own lists for an administration, one per page of candidates.

        Raises:
            QuoteMemError: ``operation_conflict`` when rows do not prove everything a page
                names: the caller showed more than the store would take.
        """
        lists: list[ConsentV1] = []
        for page in facts:
            made = self._records.admin_consent(scope, kind, page)
            if (set(made.whole()) != set(page.memory_ids)
                    or not page.memory_ids and set(page.spans) != set(made.sources)):
                self.close(scope, [made.request.rsplit(":", 1)[1]], done=False)
                raise QuoteMemError("operation_conflict", "Prepare the selection again")
            lists.append(made)
        return lists

    def close(self, scope: ScopeV1, records: Iterable[str], *, done: bool) -> None:
        """End the records: what they held of any text goes. Each keeps how many of its rows
        the store no longer holds."""
        for record in records:
            found = self._records.load(scope, record)
            if found is None or not found.live:
                continue
            units = [unit for unit in found.units if unit.item is not None]
            stored = self._writer.get_rows(
                "item", [unit.item.memory_id for unit in units if unit.item is not None])
            gone = [unit.n for unit, item in zip(units, stored, strict=True) if item is None]
            self._records.end(scope, record, DONE if done else FAILED, gone, None)
