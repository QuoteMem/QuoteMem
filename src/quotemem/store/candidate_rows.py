"""Read the rows a forget builds its units from (``forget.units.CandidateRow``).

What a memory replaced is found by the stored links and versions, never by comparing words:
the memories its versions ended, the statement versions a correction refuted, and the
earlier versions of its own that a correction replaced.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Final, cast

from quotemem.core.entities import DESCRIPTIVE, USER, MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.forgotten_names import tie_of
from quotemem.core.privacy import reached
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import name_norm
from quotemem.forget.units import CandidateRow
from quotemem.identity.records import IdentityFieldsV1
from quotemem.store.entity_ops import Row, TxnRows
from quotemem.store.memory_commit import readability

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.core.readability import Readability
    from quotemem.store.writer import Writer

_PERSON: Final = "person"
_REPLACES: Final = frozenset({"correction", "retraction"})
"""The reasons under which a revision replaces what its earlier versions said."""


class _Reader:
    def __init__(self, txn: TxnRows) -> None:
        self._txn = txn
        self._read: Readability = readability(txn)

    def _text(self, span: QuoteSpanV1) -> tuple[str, int | None]:
        """What a person can still read of a quote, and when the store received it if the
        user said it."""
        part = self._txn.get("evidence", span.evidence_id)
        if part is None or not self._read.p_span(span):
            return "", None
        data = str(part["text"]).encode("utf-8")
        start, end = span.byte_start - part["byte_start"], span.byte_end - part["byte_start"]
        if not 0 <= start < end <= len(data):
            return "", None
        received = cast(int, part["ingested_commit_seq"]) if (
            part["role"] == MESSAGE_ROLE_USER and part["speaker_entity"] in (None, USER)) else None
        return data[start:end].decode("utf-8"), received

    def _around(self, span: QuoteSpanV1) -> tuple[QuoteSpanV1, str] | None:
        """The sentence a quote is a part of, as far as a person can still read it; None for a
        quote that is all of its sentence."""
        part = self._txn.get("evidence", span.evidence_id)
        evidence = self._read.evidence(span.evidence_id)
        if part is None or evidence is None or not self._read.p_span(span):
            return None
        rest = reached(span, str(part["text"]), int(part["byte_start"]), evidence.withheld_spans)
        whole = span.model_copy(update={
            "byte_start": min((span.byte_start, *(piece.byte_start for piece in rest))),
            "byte_end": max((span.byte_end, *(piece.byte_end for piece in rest)))})
        text, _ = self._text(whole)
        return (whole, text) if rest and text else None

    def versions(self, item: Row) -> list[Row]:
        """The versions of a memory its history still tells, the head first."""
        first = cast("int | None", item.get("history_from"))
        found: list[Row] = []
        identity: str | None = item["current_revision_id"]
        while identity is not None:
            row = self._txn.get("revision", identity)
            if row is None or (first is not None and row["version"] < first):
                break
            found.append(row)
            identity = row["previous_revision_id"]
        return found

    def row(self, item: Row, why: str = "") -> CandidateRow | None:
        versions = self.versions(item)
        if not versions:
            return None
        head = versions[0]
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        if snapshot.erased:
            return None
        snapshot = self._txn.named_as_told(head, snapshot)
        earlier: list[tuple[str, str]] = []
        earlier_quotes: list[QuoteSpanV1] = []
        prior_sources: list[tuple[str, str, tuple[QuoteSpanV1, ...]]] = []
        replaced = head["reason_code"] in _REPLACES
        for version in versions[1:]:
            content = MemorySnapshotV2.model_validate(version["snapshot"])
            if (replaced and not content.erased and self._read.p_ver(content)
                    and content.statement_digest != snapshot.statement_digest):
                if content.statement not in {text for _, text in earlier}:
                    earlier.append((version["object_id"], content.statement))
                prior_sources.append((version["object_id"], content.statement,
                                      tuple(content.quote_spans)))
                earlier_quotes += [span for span in content.quote_spans
                                   if span not in earlier_quotes]
            replaced = replaced or version["reason_code"] in _REPLACES
        ended: list[str] = []
        corrects: list[tuple[str, str]] = []
        for version in versions:
            for link in self._txn.links_of(version["object_id"]):
                target = cast(str, link["target_key"])
                if link["link_type"] == "supersedes" and target != item["object_id"]:
                    ended.append(target)
                elif link["link_type"] == "corrects_history":
                    revision = self._txn.get("revision", target)
                    if revision is not None and revision["memory_id"] != item["object_id"]:
                        corrects.append((revision["memory_id"], target))
        texts = [self._text(span) for span in snapshot.quote_spans]
        bearers = {snapshot.entity_id, *snapshot.about_entity_ids} - {USER}
        apart, written = self._identity(*bearers) if len(bearers) == 1 else ((), ())
        return CandidateRow(
            memory_id=item["object_id"], revision_id=head["object_id"],
            statement=snapshot.statement, statement_digest=snapshot.statement_digest,
            lifecycle=item["lifecycle_state"], readable=self._read.p_ver(snapshot),
            quotes=tuple(snapshot.quote_spans), quote_texts=tuple(text for text, _ in texts),
            groups=tuple(tuple(group) for group in snapshot.support_groups),
            entity_id=snapshot.entity_id, about=tuple(snapshot.about_entity_ids),
            names=tuple(dict.fromkeys(entry.name for entry in given_naming(snapshot.naming))),
            keywords=tuple(snapshot.keywords), earlier=tuple(earlier),
            prior_sources=tuple(prior_sources), earlier_quotes=tuple(earlier_quotes),
            replaces=tuple(dict.fromkeys(ended)),
            corrects=tuple(dict.fromkeys(corrects)),
            around=tuple(found for span in snapshot.quote_spans
                         if (found := self._around(span)) is not None),
            received_seq=max((seq for _, seq in texts if seq is not None), default=None),
            maybe=apart, why=why,
            called=tie_of(snapshot.statement) if len(bearers) == 1 and self._txn.names_apart
            else None,
            sensitive=bool(snapshot.sensitivity_classes),
            labels=tuple(dict.fromkeys((*(
                entry.name for entry in snapshot.naming if entry.name_kind == DESCRIPTIVE),
                *written))),
            people=tuple(tuple(entry.name for entry in snapshot.naming if entry.entity_id == person)
                         for person in sorted(bearers) if self._person(person)))

    def _person(self, bearer: str) -> bool:
        entity = self._txn.get("entity", bearer)
        return entity is not None and (
            entity.get("entity_type") or "").strip().casefold() == _PERSON

    def _identity(self, bearer: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Whom an Add held a bearer apart from, unsettled (``possible_links``), and the
        spelling it stored the bearer under, as the messages write it (``as_written``)."""
        entity = self._txn.get("entity", bearer)
        if entity is None or not entity.get("identity"):
            return (), ()
        identity = IdentityFieldsV1.model_validate(entity["identity"])
        written = [self._text(QuoteSpanV1(
            evidence_id=span.evidence_id, byte_start=span.byte_start, byte_end=span.byte_end))[0]
            for span in identity.as_written]
        return tuple(sorted(identity.possible_links())), tuple(
            dict.fromkeys(text for text in written if text))


def candidate_rows(
    writer: Writer, scope: ScopeV1, memory_ids: Iterable[str], *, now: int, why: str = "",
) -> tuple[CandidateRow, ...]:
    """The rows of ``memory_ids``, then those their links and successors name.

    A memory that followed a candidate is read as well: a request that finds the old parking
    space must also see the statement that still denies it. One step each way is enough,
    as a longer chain only matters when its members were found themselves.

    Args:
        writer: The scope's Writer.
        scope: Whose memories.
        memory_ids: What any finder offers, the best match first. Ids that are gone, erased
            or of another scope are left out.
        now: The time the predicates read at.
        why: Which finder offered them.
    """
    found: dict[str, CandidateRow | None] = {}
    with writer.write_scope():
        txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, "")
        reader = _Reader(txn)

        def add(memory_id: str, reason: str) -> None:
            if memory_id in found:
                return
            item = txn.get("item", memory_id)
            found[memory_id] = reader.row(item, reason) if item is not None and (
                item["scope_kind"], item["scope_id"]) == (
                    scope.scope_kind, scope.scope_id) else None

        for memory_id in dict.fromkeys(memory_ids):
            add(memory_id, why)
        for row in [row for row in found.values() if row is not None]:
            for memory_id in (*row.replaces, *(memory_id for memory_id, _ in row.corrects)):
                add(memory_id, "replaced")
            for link in txn.links_to("supersedes", row.memory_id):
                source = txn.get("revision", link["source_revision_id"])
                if source is not None:
                    add(source["memory_id"], "followed")
    return tuple(row for row in found.values() if row is not None)


def bearer_forms(
    writer: Writer, scope: ScopeV1, entity_id: str, *, now: int,
) -> tuple[str, ...]:
    """Every spelling the store's naming rows give one entity."""
    with writer.write_scope():
        txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, "")
        forms = {name_norm(row["name"]): str(row["name"]) for row in txn.names_of(entity_id)}
    return tuple(sorted(forms.values(), key=len, reverse=True))
