"""One metadata-only reception census before Finalize opens any source body."""

from __future__ import annotations

import hashlib
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import batched
from typing import Any, NamedTuple, cast

from pydantic import TypeAdapter

from quotemem.core.admission import session_request_family
from quotemem.core.artifacts import RequestLedgerV1
from quotemem.core.controls import ControlRowV1, RequestLedgerValueV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ArtifactId, ContentBindingDigest, base64url, canonical_json
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import SessionInventoryDurableRunInputV2
from quotemem.core.technical_types import RequestProgressV1
from quotemem.core.work import FinalizeSourceHeaderV1
from quotemem.ingestion.inventory import (
    MetadataRequestInventories,
    RequestHeaderReading,
    _Read,  # pyright: ignore[reportPrivateUsage]
    _request_coordinates,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.ingestion.receipts import inspect_ledger
from quotemem.ingestion.request_order import RequestOrder
from quotemem.store.domain import SessionTargetRunRowV1
from quotemem.store.indexed import MAX_IN_VALUES, MAX_PAGE_SIZE, IndexedReader, RunFamilies
from quotemem.store.row_cache import (
    MEMBERSHIP_ANY,
    MISSING,
    BorrowWatch,
    membership_family,
    membership_key,
)
from quotemem.store.writer import Writer

_MAX_RECORDS = 100_000
_INVENTORY = TypeAdapter(MetadataRequestInventories)


class FinalizeReceiptPreparationChanged(QuoteMemError):
    """The census borrow changed; rebuild it before using any source content.

    This signal carries no authority to accept changed receipt geometry. A
    caller may retry only after ending its current borrow and rechecking the
    same finalize owner, cutoff and complete reception directory.
    """

    def __init__(self) -> None:
        super().__init__("reception_stale", "Finalize reception metadata changed before use")


class ReceiptPart(NamedTuple):
    """One original part of a receipt as immutable values: identity, position, byte
    interval and receipt stamps (the fields of its ``FinalizeSourceHeaderV1``)."""

    object_id: str
    ordinal: int
    part_no: int
    byte_start: int
    byte_end: int
    source_observed_at: int | None
    ingested_commit_seq: int


@dataclass(frozen=True)
class FinalizeReceipt:
    """One fixed request; shared ledger authority belongs to the parent census."""

    session_id: str
    request_id: str
    _inventory_json: str
    _header_json: tuple[str, ...]

    @property
    def inventory(self) -> MetadataRequestInventories:
        """Give each consumer its own mutable DTOs; cached authority remains immutable."""
        return _INVENTORY.validate_json(self._inventory_json)

    @property
    def headers(self) -> tuple[FinalizeSourceHeaderV1, ...]:
        """Decode only the requested receipt's fixed headers into independent objects."""
        return tuple(FinalizeSourceHeaderV1.model_validate_json(value)
                     for value in self._header_json)

    @cached_property
    def parts(self) -> tuple[ReceiptPart, ...]:
        """The receipt's parts as immutable values, decoded once per receipt.

        An Add reads the parts of every earlier receipt of its scope several times: for
        its message order, its completion split and its inventory. ``headers`` decodes
        fresh models for each reader; these values are shared, so they are read-only.
        """
        return tuple(
            ReceiptPart(header.object_id, header.ordinal, header.part_no, header.byte_start,
                        header.byte_end, header.source_observed_at, header.ingested_commit_seq)
            for header in self.headers
        )

    @cached_property
    def visibility(self) -> tuple[int, ...]:
        """The visibility commit of each receipt binding of the request's inventory, decoded
        once per receipt; one binding for a request the census admitted."""
        return tuple(binding.visibility_commit_seq for binding in self.inventory.receipts)

    def request_order(self) -> RequestOrder:
        """Read chronology from the same headers the census proved against the receipt."""
        parts = self.parts
        if not parts:
            raise QuoteMemError("parity_mismatch", "Finalize receipt has no original parts")
        first = min(parts, key=lambda part: (part.ordinal, part.part_no, part.object_id))
        observed = [part.source_observed_at for part in parts
                    if part.source_observed_at is not None]
        return RequestOrder(
            (first.ordinal, first.part_no, first.object_id), first.source_observed_at,
            first.ingested_commit_seq, bool(observed), min(observed, default=None),
        )

    def resident_bytes(self) -> int:
        """Measure retained receipt text without decoding or copying its JSON; the decoded
        parts and bindings are charged a fixed size each."""
        return (
            sys.getsizeof(self) + sys.getsizeof(self.__dict__)
            + sys.getsizeof(self.session_id) + sys.getsizeof(self.request_id)
            + sys.getsizeof(self._inventory_json) + sys.getsizeof(self._header_json)
            + sum(sys.getsizeof(value) for value in self._header_json)
            + 256 * (len(self._header_json) + 1)
        )


@dataclass(frozen=True)
class FinalizeReceiptCensus:
    """A borrowed metadata result; it grants neither content access nor a write."""

    receipt_high_watermark: int
    past: tuple[FinalizeReceipt, ...]
    keys: tuple[tuple[str, str], ...]
    token: int
    # The finalize scans recheck the census between every row they read; the
    # watch answers each recheck in O(1) instead of once per census key.
    watch: BorrowWatch = field(compare=False, repr=False)

    def matches(self, writer: Writer) -> bool:
        """Include absent membership and omitted peers in every cache recheck."""
        return writer.is_watch_unchanged(self.watch)

    def validate(self, writer: Writer, check: Callable[[], None]) -> None:
        """Recheck the actual borrow and metadata before opening or reusing content."""
        check()
        if not self.matches(writer):
            raise FinalizeReceiptPreparationChanged()
        check()


@dataclass(frozen=True)
class _SessionReceipts:
    """One session's part of the reception census, memoized while its rows are unchanged.

    ``runs`` is the session's complete Run directory as the census enumerated
    it; a later census reuses this part only for an identical directory, and
    ``proof`` names every row the part read, so an unchanged directory and
    proof mean the same rows produce the same part. Set membership is proven
    by those enumerations and by the census's own complete source cover, not
    by membership keys: every Add retires the scope-wide Run and Evidence
    sets, which made every session's part be rebuilt by every Add.
    """

    runs: tuple[tuple[str, str, str | None, str | None], ...]
    accepted: int
    entries: tuple[tuple[int, FinalizeReceipt, tuple[str, ...]], ...]
    keys: frozenset[tuple[str, str]]
    proof: tuple[tuple[str, str], ...]
    bound: int | None
    """The cutoff this part was read at when it left out a later receipt, else None."""

    def resident_bytes(self) -> int:
        """Estimate retained bytes: the receipts plus the census and proof keys."""
        return 512 + sum(entry.resident_bytes() + 64 * len(parts)
                         for _visibility, entry, parts in self.entries) + 128 * (
            len(self.keys) + len(self.proof) + len(self.runs)
        )


def _scope_session_runs(
    writer: Writer, reader: IndexedReader, scope: ScopeV1, check: Callable[[], None],
) -> Mapping[str, tuple[tuple[str, str, str | None, str | None], ...]]:
    """Enumerate the scope's ingestion Runs by session: identity, commit mode, admission and input.

    Each session's Runs in ascending id order, as a scan of that session alone returns them.
    They come from the Writer's per-scope Run index (``store.scope_runs``), which re-reads
    only the Runs retired since its last read: a census ran again whenever another Add of
    the scope was received, and scanning every Run of the user's history at each was the
    largest part of an Add on a busy host.
    """
    runs = writer.scope_runs().snapshot(writer, reader, scope, check)
    if len(runs.runs) > _MAX_RECORDS:
        raise QuoteMemError("budget_exceeded", "Finalize reception history is too large")
    check()
    return runs.by_target


def _attaches(commit_mode: str, input_ref: str | None) -> bool:
    """Whether a Run of a session's directory can attach a receipt: an orchestrator's
    Run with an input."""
    return commit_mode == "orchestrator" and input_ref is not None


def _inspect_session(
    writer: Writer, reader: IndexedReader, scope: ScopeV1, reference: dict[str, Any],
    runs: tuple[tuple[str, str, str | None, str | None], ...],
    headers: Mapping[str, FinalizeSourceHeaderV1], receipt_high_watermark: int,
    check: Callable[[], None], *,
    token: int, by_request: Mapping[tuple[str, str], Sequence[FinalizeSourceHeaderV1]],
    families: Mapping[str, Sequence[Mapping[str, Any]]],
) -> _SessionReceipts:
    """Read one session's ledger, attached receipts and request coordinates.

    Its per-request entries live in the Writer's per-row table: the census
    itself, one entry per cutoff, is larger than the scan table's whole
    budget and evicted them on every Add.
    """
    memo = writer.binding_memo()
    read = _Read(writer, scope)
    keys: set[tuple[str, str]] = {("run", run[0]) for run in runs}
    proof: set[tuple[str, str]] = {MEMBERSHIP_ANY, *keys}
    control = ControlRowV1.model_validate(read.row("control", reference["object_id"]))
    if (control.key, control.version) != (reference["key"], reference["version"]) or (
        not isinstance(control.value, RequestLedgerValueV1)
    ):
        raise QuoteMemError("parity_mismatch", "Finalize reception directory changed its row")
    session_hash = control.key.rsplit(":", 1)[1]
    accepted: dict[ContentBindingDigest, RequestProgressV1] = {}

    def observe(key: ContentBindingDigest, progress: RequestProgressV1) -> None:
        if len(accepted) == _MAX_RECORDS:
            raise QuoteMemError("budget_exceeded", "Finalize reception exceeds its Add bound")
        accepted[key] = progress

    def ledger_block(reference: ArtifactId) -> RequestLedgerV1:
        body = read.artifact(reference, "request_ledger")
        if not isinstance(body, RequestLedgerV1):
            raise QuoteMemError("parity_mismatch", "Finalize reception changed its ledger kind")
        return body

    inspect_ledger(
        control.value, writer.bind_content("add-request-key", {"lookup": "finalize"}),
        ledger_block, writer.bind_content, observe=observe,
    )
    admissions = {value.admission_digest for value in accepted.values()}
    identities: dict[ContentBindingDigest, tuple[str, str]] = {}
    for object_id, commit_mode, admission_digest, input_ref in runs:
        check()
        if not _attaches(commit_mode, input_ref) or admission_digest not in admissions:
            continue
        run = SessionTargetRunRowV1.model_validate(read.row("run", object_id))
        if run.input_ref is None:
            raise QuoteMemError("reception_stale", "Finalize receipt lost its attached input")
        body = read.artifact(run.input_ref, "run_input", run.object_id)
        if not isinstance(body, SessionInventoryDurableRunInputV2):
            raise QuoteMemError("unsupported_variant", "Finalize reception needs V2 receipts")
        identity = body.business_key.session_id, body.business_key.request_id
        request_key = writer.bind_content("add-request-key", {
            "scope_id": scope.scope_id, "session_id": identity[0],
            "request_id": identity[1],
        })
        if (
            base64url(hashlib.sha256(identity[0].encode()).digest())[:22] != session_hash
            or run.target_kind != "session" or run.target_id != session_hash
            or (run.scope_kind, run.scope_id) != (scope.scope_kind, scope.scope_id)
            or body.request_key != request_key or request_key not in accepted
            or body.admission_digest != run.admission_digest
            or accepted[request_key].admission_digest != run.admission_digest
            or request_key in identities and identities[request_key] != identity
        ):
            raise QuoteMemError("parity_mismatch", "Finalize receipt changed its directory")
        identities[request_key] = identity
    if set(identities) != set(accepted):
        raise QuoteMemError("parity_mismatch", "Finalize reception lost an attached receipt")
    entries: list[tuple[int, FinalizeReceipt, tuple[str, ...]]] = []
    bound: int | None = None
    for key, (session_id, request_id) in sorted(identities.items()):
        check()
        family = session_request_family(scope, session_id, request_id)
        membership = {
            MEMBERSHIP_ANY, membership_family("evidence"), membership_family("run"),
            membership_key("evidence", canonical_json([
                scope.scope_kind, scope.scope_id, session_id, request_id,
            ])),
            membership_key("run", family),
        }
        keys.update(membership)
        entry_key = (
            "finalize-receipt", scope.scope_kind, scope.scope_id,
            session_id, request_id, canonical_json(accepted[key]),
        )
        cached_entry = memo.lookup(entry_key)
        if cached_entry is not MISSING:
            visibility, entry, entry_keys = cast(tuple[
                int, FinalizeReceipt, tuple[tuple[str, str], ...],
            ], cached_entry)
            keys.update(entry_keys)
            proof.update(key for key in entry_keys if key[0] != "membership")
            parts = tuple(header.object_id for header in entry.headers)
            if visibility <= receipt_high_watermark:
                for header in entry.headers:
                    if headers.get(header.object_id) != header:
                        raise QuoteMemError(
                            "parity_mismatch", "Finalize receipt changed an original part",
                        )
            entries.append((visibility, entry, parts))
            continue
        inventory = _request_coordinates(
            read, reader, scope, session_id, request_id, key, accepted[key],
            receipt_high_watermark, observed=RequestHeaderReading(
                token, by_request.get((session_id, request_id), ()),
                families.get(family),
            ),
        )
        keys.update(
            (value.entity_kind, value.object_id) for value in inventory.dependencies
        )
        if not inventory.receipts:
            bound = receipt_high_watermark
            continue
        if len(inventory.receipts) != 1 or len(inventory.values) != 1:
            raise QuoteMemError("reception_stale", "Finalize receipt changed during its census")
        parts = inventory.values[0][1]
        selected_headers: list[FinalizeSourceHeaderV1] = []
        for part in parts:
            header = headers.get(part.object_id)
            if header is None or any(
                getattr(header, name) != getattr(part, name)
                for name in type(part).model_fields
            ):
                raise QuoteMemError("parity_mismatch", "Finalize receipt lost an original part")
            selected_headers.append(header)
        inventory_json = _INVENTORY.dump_json(inventory).decode("utf-8")
        header_json = tuple(header.model_dump_json() for header in selected_headers)
        entry = FinalizeReceipt(session_id, request_id, inventory_json, header_json)
        entry_keys = tuple(sorted({
            *membership,
            *((value.entity_kind, value.object_id) for value in inventory.dependencies),
            *(("evidence", part.object_id) for part in parts),
        }))
        memo.store(
            entry_key, token, entry_keys,
            (inventory.receipts[0].visibility_commit_seq, entry, entry_keys),
            value_bytes=512 + len(inventory_json.encode()) + sum(
                64 + len(value.encode()) for value in header_json
            ) + 128 * len(entry_keys),
        )
        proof.update(key for key in entry_keys if key[0] != "membership")
        entries.append((
            inventory.receipts[0].visibility_commit_seq, entry,
            tuple(part.object_id for part in parts),
        ))
    keys.update(proof)
    keys.update((value.entity_kind, value.object_id) for value in read.dependencies.values())
    proof.update((value.entity_kind, value.object_id) for value in read.dependencies.values())
    return _SessionReceipts(
        runs, len(accepted), tuple(entries), frozenset(keys), tuple(sorted(proof)), bound,
    )


def _census_headers(
    writer: Writer, reader: IndexedReader, scope: ScopeV1, check: Callable[[], None],
) -> Mapping[str, FinalizeSourceHeaderV1]:
    """Read every Evidence header of the exact scope, whatever its state or receipt.

    One Add reads its census three times, at its freeze, its session and its
    completion, and every Add adds rows to the scope. The headers come from
    the Writer's per-scope index (``ScopeEvidenceIndex.snapshot``), which
    re-reads only the rows retired since its last read, so a late Add of a
    long user does not read every earlier header again. The returned mapping
    is shared: callers must not change it.
    """
    snapshot = writer.scope_evidence().snapshot(reader, scope, check)
    check()
    headers = snapshot.headers
    if len(headers) > _MAX_RECORDS:
        raise QuoteMemError("budget_exceeded", "Finalize reception exceeds its source bound")
    if any(
        (header.tenant_id, header.scope_kind, header.scope_id)
        != (writer.tenant_id, scope.scope_kind, scope.scope_id) for header in headers.values()
    ):
        raise QuoteMemError("scope_denied", "Finalize reception crossed its exact tenant scope")
    snapshot.note(scope)
    return headers


type _SessionRuns = tuple[tuple[str, str, str | None, str | None], ...]
"""One session's Run directory: each Run's id, commit mode, admission and input."""


def _session_key(scope: ScopeV1, reference: Mapping[str, Any]) -> tuple[str, str, str, str, int]:
    """The memo key of one session's part at its ledger's version."""
    return ("finalize-receipt-session", scope.scope_kind, scope.scope_id,
            reference["object_id"], reference["version"])


def _session_runs(
    scope_runs: Mapping[str, _SessionRuns], reference: Mapping[str, Any],
) -> _SessionRuns:
    """The Run directory of one ledger's session, empty for a session with no Run."""
    return scope_runs.get(reference["key"].rsplit(":", 1)[1], ())


def _serves(part: _SessionReceipts, runs: _SessionRuns, receipt_high_watermark: int) -> bool:
    """Whether a kept part is its session's part at this cutoff: read from the same Run
    directory, and leaving out no receipt at another cutoff."""
    return part.runs == runs and (part.bound is None or part.bound == receipt_high_watermark)


def _read_ahead(
    writer: Writer, reader: IndexedReader, scope_runs: Mapping[str, _SessionRuns],
    references: Sequence[Mapping[str, Any]],
) -> Mapping[str, Sequence[Mapping[str, Any]]]:
    """Read what a run of sessions' inspections read one by one, a page per statement.

    An inspection reads its session's ledger Control, each attached receipt's Run and that
    Run's input Artifact by identity, and pages each request's receipt Run family
    (``_inspect_session``, ``inventory._receipt``); a scope whose every session needs
    inspecting read its whole history one statement per row and per request. The rows
    named here are those reads' rows, or more: each inspection still reads and checks
    its own (``Writer.read_ahead``).

    Returns:
        The complete receipt Run family of each request those Runs attach, by its
        idempotency key: the rows the request's own page returns. A family not read
        whole here is left out, and its request pages it.
    """
    if not references:
        return {}
    writer.read_ahead("control", (reference["object_id"] for reference in references))
    attached = [
        (run_id, input_ref)
        for reference in references
        for run_id, commit_mode, _admission, input_ref in _session_runs(scope_runs, reference)
        if input_ref is not None and _attaches(commit_mode, input_ref)
    ]
    writer.read_ahead("artifact", (input_ref for _, input_ref in attached))
    keys: dict[str, None] = {}
    for batch in batched(dict.fromkeys(run_id for run_id, _ in attached), MAX_PAGE_SIZE):
        keys.update((row["idempotency_key"], None)
                    for row in writer.get_rows("run", batch) if row is not None)
    families: dict[str, Sequence[Mapping[str, Any]]] = {}
    for batch in batched(keys, MAX_IN_VALUES):
        page = reader.page(RunFamilies(
            run_kind="session_ingestion", idempotency_keys=batch), limit=MAX_PAGE_SIZE)
        if len(page) == MAX_PAGE_SIZE:
            continue  # Possibly cut short: each of these requests pages its own family.
        found: dict[str, list[Mapping[str, Any]]] = {key: [] for key in batch}
        for raw in page:
            found[raw["idempotency_key"]].append(raw)
        families.update(found)
    return families


def inspect_finalize_receipts(
    writer: Writer, scope: ScopeV1, *, receipt_high_watermark: int,
    check: Callable[[], None],
) -> FinalizeReceiptCensus:
    """Join the complete reception directory to original V2 receipt coordinates.

    The cutoff is an already-authorized tenant commit sequence. Current ledger
    membership is never mistaken for the original freeze: future receipts are
    authenticated but their source coordinates are not included. Missing past
    parts, whole requests or sessions refuse before any Evidence body is read.
    """
    if type(receipt_high_watermark) is not int or receipt_high_watermark < 0:
        raise QuoteMemError("invalid_request",
                            "Finalize reception requires its exact commit cutoff")
    check()
    scope = ScopeV1.model_validate(scope.model_dump(mode="json"))
    # A long history's census is megabytes; the scan table's 16 MB budget let
    # it evict, or refuse, it before the same Add's later reads asked for it.
    memo = writer.binding_memo()
    memo_key = (
        "finalize-receipts", scope.scope_kind, scope.scope_id, receipt_high_watermark,
    )
    cached = memo.lookup(memo_key)
    if cached is not MISSING:
        result = cast(FinalizeReceiptCensus, cached)
        result.validate(writer, check)
        return result
    token = writer.storage_epoch
    keys: set[tuple[str, str]] = {
        MEMBERSHIP_ANY, membership_family("evidence"), membership_family("control"),
        membership_family("run-scope"), membership_family("run"),
        membership_key("evidence", f"{scope.scope_kind}:{scope.scope_id}"),
        membership_key("control", f"request_ledger:{scope.scope_id}"),
        membership_key("run-scope", f"{scope.scope_kind}:{scope.scope_id}"),
    }
    reader = IndexedReader(writer.runtime.workspace, writer.entities, tenant_id=writer.tenant_id)
    headers = _census_headers(writer, reader, scope, check)
    keys.update(("evidence", identifier) for identifier in headers)
    by_request: dict[tuple[str, str], list[FinalizeSourceHeaderV1]] = defaultdict(list)
    for header in headers.values():
        by_request[header.session_id, header.request_id].append(header)

    # Session parts live in the per-row table (``_inspect_session``).
    session_memo = writer.binding_memo()
    past: list[FinalizeReceipt] = []
    covered: set[str] = set()
    accepted_count = 0
    ledger_count = 0
    run_count = 0
    scope_runs: Mapping[str, tuple[tuple[str, str, str | None, str | None], ...]] | None = None
    # The scope's ledgers, re-read only where written since the last census
    # (``ScopeLedgerIndex``): listing them all cost a freeze about a second at 1k memories.
    ordered = writer.scope_ledgers().snapshot(writer, reader, scope, check).ordered
    kept: dict[str, _SessionReceipts | None] = {}
    families: Mapping[str, Sequence[Mapping[str, Any]]] = {}
    for position, reference in enumerate(ordered):
        check()
        ledger_count += 1
        if ledger_count > _MAX_RECORDS:
            raise QuoteMemError("budget_exceeded", "Finalize reception directory is too large")
        if scope_runs is None:
            scope_runs = _scope_session_runs(writer, reader, scope, check)
        if reference["object_id"] not in kept:
            # A page of sessions at a time: the parts this census keeps, and one read of
            # the rows the others read row by row (``_read_ahead``).
            page = ordered[position:position + MAX_PAGE_SIZE]
            kept.clear()
            for following in page:
                found = session_memo.lookup(_session_key(scope, following))
                part = None if found is MISSING else cast(_SessionReceipts, found)
                kept[following["object_id"]] = part if part is not None and _serves(
                    part, _session_runs(scope_runs, following), receipt_high_watermark,
                ) else None
            families = _read_ahead(writer, reader, scope_runs, [
                following for following in page if kept[following["object_id"]] is None
            ])
        runs = _session_runs(scope_runs, reference)
        run_count += len(runs)
        if run_count > _MAX_RECORDS:
            raise QuoteMemError("budget_exceeded", "Finalize reception history is too large")
        session_key = _session_key(scope, reference)
        session = kept[reference["object_id"]]
        if session is None:
            session = _inspect_session(
                writer, reader, scope, reference, runs, headers, receipt_high_watermark,
                check, token=token, by_request=by_request, families=families,
            )
            session_memo.store(
                session_key, token, session.proof, session,
                value_bytes=session.resident_bytes(),
            )
        accepted_count += session.accepted
        if accepted_count > _MAX_RECORDS:
            raise QuoteMemError("budget_exceeded", "Finalize reception exceeds its Add bound")
        keys.update(session.keys)
        for visibility, entry, parts in session.entries:
            if visibility > receipt_high_watermark:
                continue
            for part in parts:
                if part not in headers:
                    raise QuoteMemError("parity_mismatch",
                                        "Finalize receipt lost an original part")
                covered.add(part)
            past.append(entry)
    if covered != {identifier for identifier, header in headers.items()
                   if header.ingested_commit_seq <= receipt_high_watermark}:
        raise QuoteMemError("parity_mismatch",
                            "Finalize sources differ from complete accepted receipts")
    result = FinalizeReceiptCensus(
        receipt_high_watermark, tuple(sorted(past, key=lambda value: (
            value.session_id, value.request_id,
        ))), tuple(sorted(keys)), token, writer.watch_borrowed_rows(keys, token),
    )
    result.validate(writer, check)
    size = (
        sys.getsizeof(result) + sys.getsizeof(result.__dict__)
        + sys.getsizeof(result.past) + sys.getsizeof(result.keys)
        + sum(receipt.resident_bytes() for receipt in result.past)
        # The census and its watch retain the dependency keys as well as the
        # memo's proof. Charge their strings and the watch's set conservatively.
        + sum(sys.getsizeof(key) + sum(sys.getsizeof(part) for part in key)
              for key in result.keys)
        + sys.getsizeof(frozenset(result.keys))
    )
    memo.store(memo_key, token, result.keys, result, value_bytes=size)
    return result
