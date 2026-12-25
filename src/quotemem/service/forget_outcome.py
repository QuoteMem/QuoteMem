"""Take a read of a forget's result, independent of its write receipt."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from typing import Final, cast, get_args

from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import MAX_REMAINS, ForgetRemainV1, RemainKind
from quotemem.core.forget_match import tied_name
from quotemem.core.forget_outcome import (
    BUNDLED,
    EVIDENCE,
    Finding,
    Observed,
    Outcome,
    Reading,
    Requested,
    judge_outcome,
    parts_between,
)
from quotemem.core.forget_parts import BEARER, RELATION, TIME, WHOLE, Part, Parts, Target, Wish
from quotemem.core.forget_reword import code_forms, codes_of, listed_values
from quotemem.core.forget_state import ForgetIntentV1
from quotemem.core.privacy import clause_pieces
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import token_contained, token_seq, token_spans
from quotemem.forget.account import Account
from quotemem.forget.request_record import (
    UNFINISHED,
    ForgetRequestV1,
    LeftOpen,
    LeftV1,
    Stop,
    UnitV1,
    rows_refused,
)
from quotemem.forget.source_clauses import shared_bearer
from quotemem.forget.units import CandidateRow
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.forget_kernel.surfaces import BARRIER, StoreSurfaces
from quotemem.service.forget_hooks import Refusal, RemainRef, Veto
from quotemem.service.forget_parts import BoundWish, bound_wish, read_sources
from quotemem.service.forget_sequence import WriterStore, scope_seq
from quotemem.store.erasure_gate import gate_for
from quotemem.store.session_labels import stored_labels
from quotemem.store.writer import Writer

_ID: Final = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")
_PLAN: Final = "plan"
NOT_CHECKED: Final = RemainRef(_PLAN, _PLAN, PublicRemainKind.UNCHECKED.value)
"""A check that gave no answer and names no place."""
_MEMORIES: Final = frozenset({Surface.MEMORY_HEAD.value, "memory"})
_MESSAGES: Final = frozenset({Surface.EVIDENCE.value, "session"})
_SHOWN: Final = frozenset({
    Surface.REVISION.value, Surface.ENTITY_NAME.value, Surface.SEARCH_STATE.value})
"""Surfaces that show a memory or a message (`_shown`)."""

type Heads = Callable[[ScopeV1, Sequence[str]], Mapping[str, CandidateRow]]


@dataclass(frozen=True, slots=True)
class SharedCitation:
    """A name cut out of an association, with two independent citations of its role."""

    person: str
    event: str
    role: QuoteSpanV1
    name: str = field(repr=False)


def subject_only(
    scope: ScopeV1, heads: Heads, record: ForgetRequestV1 | None, taken: Set[str],
) -> frozenset[tuple[str, str]]:
    """Bind a subject-only citation to the exact revision before its removal."""
    if record is None or not (words := record.words):
        return frozenset()
    removed = {u.row for u in record.units if u.item and u.item.part == WHOLE
               and u.row in taken and u.asked and not u.protected
               and u.exact_sources and not u.sources}
    if not removed:
        return frozenset()
    refused = rows_refused(record.units, taken)
    kept = {u.row for u in record.units if u.item and u.item.part == WHOLE
            and u.row in refused}
    if not kept:
        return frozenset()
    rows = heads(scope, sorted(removed | kept))
    return frozenset(
        (key, rows[key].revision_id) for key in removed if key in rows
        and any(shared_bearer(rows[key], rows[other], words)
                for other in kept if other in rows))


def shared_citations(
    scope: ScopeV1, heads: Heads, units: Sequence[UnitV1], taken: Set[str],
) -> tuple[SharedCitation, ...]:
    """Bind a nested naming quote to the very assertion whose name is being cut."""
    cuts = [u for u in units if u.item and u.item.part == WHOLE and u.row in taken
            and u.exact_sources and len(u.sources) == 1]
    others = {u.row for u in units if u.item and u.item.part == WHOLE} - taken
    if not cuts or len(others) < 2:
        return ()
    rows = heads(scope, sorted(others | {u.row for u in cuts}))
    kept = [r for key, r in rows.items() if key in others and r.readable]
    result: list[SharedCitation] = []
    for unit in cuts:
        gone = rows.get(unit.row)
        if not gone or len(gone.quotes) != 1 or not gone.quote_texts or not gone.about:
            continue
        full, cut = gone.quotes[0], unit.sources[0]
        sentence = gone.quote_texts[0]
        if len(request_sentences(sentence)) != 1 or len(clause_pieces(sentence)) != 1:
            continue
        for identity in kept:
            if (identity.entity_id not in gone.about or len(identity.quotes) != 1
                    or not identity.quote_texts):
                continue
            inner = identity.quotes[0]
            if not (full.evidence_id == inner.evidence_id == cut.evidence_id
                    and full.byte_start <= inner.byte_start <= cut.byte_start
                    and cut.byte_end <= inner.byte_end <= full.byte_end and inner != full):
                continue
            raw = identity.quote_texts[0].encode()
            if len(raw) != inner.byte_end - inner.byte_start:
                continue
            a, b = cut.byte_start - inner.byte_start, cut.byte_end - inner.byte_start
            name = raw[a:b].decode(errors="ignore")
            if name not in gone.names or name not in identity.names:
                continue
            # Only a name on one end of the nested quote leaves a single role.
            left, right = raw[:a].strip(), raw[b:].strip()
            if bool(left) == bool(right):
                continue
            value = left or right
            if not token_seq(value.decode(errors="ignore")):
                continue
            start = inner.byte_start + (raw.index(left) if left else raw.index(right, b))
            role = inner.model_copy(update={"byte_start": start, "byte_end": start + len(value)})
            for event in kept:
                if (event.entity_id == gone.entity_id and event.memory_id != identity.memory_id
                        and full in event.quotes and identity.entity_id not in event.about
                        and not token_contained(name, event.statement)):
                    result.append(SharedCitation(identity.memory_id, event.memory_id, role, name))
    return tuple(result)


def still_joined(
    scope: ScopeV1, heads: Heads, links: Sequence[SharedCitation],
    read: Callable[[Sequence[QuoteSpanV1]], Sequence[str]],
) -> dict[str, str]:
    """The same readable bytes still tie a named person to the retained event."""
    if not links:
        return {}
    rows = heads(scope, sorted({key for link in links for key in (link.person, link.event)}))
    found: dict[str, str] = {}
    for link in links:
        person, event = rows.get(link.person), rows.get(link.event)
        if not person or not event or not person.readable or not event.readable:
            continue
        role = link.role
        if len(person.quotes) != 1 or not token_contained(link.name, person.statement):
            continue
        # A masked quote can keep its stored coordinates. Check exactly
        # the readable interval a person sees, including its original offset.
        inner, = person.quotes
        text, = read((inner,))
        raw = text.encode()
        start = inner.byte_start + len(raw) - len(raw.lstrip())
        value = raw.strip()
        if (inner.evidence_id != role.evidence_id or start != role.byte_start
                or start + len(value) != role.byte_end or not token_seq(text)):
            continue
        for q, current in zip(event.quotes, read(event.quotes), strict=True):
            if (q.evidence_id != role.evidence_id or q.byte_start > start
                    or role.byte_end > q.byte_end):
                continue
            data = current.encode()
            low, high = start - q.byte_start, role.byte_end - q.byte_start
            if data[low:high] == value and token_seq((data[:low] + b" " + data[high:]).decode()):
                found[role.evidence_id] = text.strip()
    return found


def _identifiers(text: str) -> tuple[str, ...]:
    """Leave secret spans to the value sweep. A fragment is not an assertion."""
    from quotemem.agent.secrets import secret_spans

    outside: list[str] = []
    start = 0
    for _, low, high in secret_spans(text):
        outside.extend(codes_of(text[start:low]))
        start = high
    outside.extend(codes_of(text[start:]))
    return tuple(dict.fromkeys(outside))


@dataclass(frozen=True, slots=True)
class Before:
    """The wish and its readable witnesses, held only for the erasure turn."""

    wish: Wish
    rows: tuple[Parts, ...]
    announced: frozenset[str] = frozenset()

    by_id: bool = False
    # Only the authenticated reading can authorize cuts. The additional
    # observations in wish and rows are for verification alone.
    reading: BoundWish | None = field(default=None, repr=False)

    # Only the receipt judge uses these other displayed revisions. A choice
    # never changes the write authority or exempts a source from read-back.
    other_people: tuple[tuple[str, str], ...] = ()

    def identifies_bearer(self, statement: str, bearer: str, name_fact: str,
                          quote: QuoteSpanV1) -> bool:
        """A separate naming quote may supply just the subject of a selected assertion."""
        tie = tied_name(name_fact)
        if tie is None:
            return False
        return any(
            row.statement == statement and row.bearer == bearer
            and any(p.kind == BEARER and p.quote == quote and token_contained(tie[1], p.value)
                    for p in row.parts)
            and any(p.kind == RELATION and p.quote and p.quote.evidence_id != quote.evidence_id
                    for p in row.parts)
            for row in self.rows)

    def restored(self, versions: Iterable[tuple[str, str, str]]) -> Before:
        """Rebuild erased opaque targets from this intent's own sealed tombstones.

        The selected memory no longer supplies a statement on retry. The
        original admission still identifies the versions it took. Never
        copy a tombstone into a receipt or an external request.
        """
        if not self.by_id or any(row.statement for row in self.rows):
            return self
        rows = tuple(whole(key, key, bearer, text) for key, bearer, text in versions)
        if not rows:
            return self
        targets = tuple(Target(bearer=row.bearer, part_ids=(row.parts[0].id,),
                               whole=True, values=_identifiers(row.statement))
                        for row in rows)
        return replace(self, wish=Wish(targets, ()), rows=rows)

    @classmethod
    def empty(cls) -> Before:
        """No target was attributed to this request."""
        return cls(Wish((), ()), ())


def whole(memory_id: str, revision_id: str, bearer: str, statement: str) -> Parts:
    """An opaque row of the current prepare. It cannot support a detail edit."""
    part = Part(id=memory_id, kind=WHOLE, text=statement, start=0,
                end=len(statement.encode()), quote=None, quoted="", value=statement,
                quoted_value="")
    return Parts(memory_id=memory_id, revision_id=revision_id, bearer=bearer,
                 statement=statement, parts=(part,))


def bind_selection(
    reading: BoundWish | None, independent: Before, announced: frozenset[str],
) -> Before:
    """A split can refine a picked row. It cannot discharge a separate instruction."""
    if reading is None:
        if not independent.by_id:
            return independent
        # An opaque target cannot waive loss of its own parts. Other whole
        # rows explicitly listed in the accepted preview stay announced.
        return replace(independent, announced=announced - {r.memory_id for r in independent.rows})
    wish, grounded = reading
    targets = list(wish.targets)
    rows = list(grounded)
    bound = {row.memory_id: row for row in grounded}
    for row, target in zip(independent.rows, independent.wish.targets, strict=True):
        match = bound.get(row.memory_id)
        if match is None:
            # Independent byte ranges and rows outside the offer remain
            # obligations even when other rows have an approved split.
            rows.append(row)
            targets.append(target)
            continue
        if independent.by_id:
            ids = {p.id for p in match.parts}
            for index, choice in enumerate(targets):
                if ids.intersection(choice.part_ids):
                    values = tuple(dict.fromkeys((*choice.values, *target.values)))
                    targets[index] = replace(choice, values=values)
                    break
            else:
                # The user picked this id directly. A missed nomination
                # cannot silently drop it from the request.
                rows.append(row)
                targets.append(target)
    return Before(replace(wish, targets=tuple(targets)), tuple(rows), announced,
                  independent.by_id, reading=reading)


def from_selection(
    writer: Writer, scope: ScopeV1, plan_ref: str, ids: Sequence[str], *,
    clock: Callable[[], int], spans: Sequence[QuoteSpanV1] = (),
    announced: frozenset[str] = frozenset(), by_id: bool = False,
    chat: bool = False, reading: BoundWish | None = None,
) -> Before:
    """Bind the existing prepare's selected versions before any of them is erased."""
    targets: list[Target] = []
    rows: list[Parts] = []
    with writer.write_scope():
        if by_id and (stored := writer.get_control(plan_ref)) is not None and (
                stored["value"].get("memory_id") in ids):
            intent = ForgetIntentV1.model_validate(stored["value"])
            if intent.scope_id == scope.scope_id:
                announced = frozenset(intent.listed or ()) - set(ids) - {
                    row.memory_id for row in intent.rewordings}
        if not chat:
            reading = bound_wish(writer, scope, plan_ref, now=clock(), by_id=by_id)
        covered = {row.memory_id for row in reading[1]} if reading and not by_id else set[str]()
        for key in ids:
            if key in covered:
                continue
            item = writer.get_row("item", key)
            if item is None or item["scope_id"] != scope.scope_id:
                # The worker must independently attest a prior forget.
                rows.append(whole(key, key, key, ""))
                targets.append(Target(bearer=key, part_ids=(key,), whole=True))
                continue
            revision = item["current_revision_id"]
            head = writer.get_row("revision", revision)
            if head is None or not head.get("snapshot"):
                rows.append(whole(key, revision, key, ""))
                targets.append(Target(bearer=key, part_ids=(key,), whole=True))
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            bearer = snapshot.entity_id or key
            rows.append(whole(key, revision, bearer, snapshot.statement))
            values: tuple[str, ...] = ()
            if by_id:
                # An identifier supported on both sides is a value in its
                # own right, even if a later question masks it completely.
                codes = _identifiers(snapshot.statement)
                if codes and len(snapshot.quote_spans) == 1:
                    quote = snapshot.quote_spans[0]
                    source = writer.get_row("evidence", quote.evidence_id)
                    if source is not None and source["scope_id"] == scope.scope_id:
                        text = (source.get("text") or "").encode()
                        start = quote.byte_start - source["byte_start"]
                        end = quote.byte_end - source["byte_start"]
                        body = text[start:end].decode(errors="replace")
                        values = tuple(code for code in codes if code_forms(code, body))
            targets.append(Target(bearer=bearer, part_ids=(key,), whole=True, values=values))
        for index, span in enumerate(spans):
            key = f"span{index}"
            source = writer.get_row("evidence", span.evidence_id)
            if source is None or source["scope_id"] != scope.scope_id:
                continue
            text = (source.get("text") or "").encode()
            offset = source["byte_start"]
            selected = text[span.byte_start - offset:span.byte_end - offset].decode(
                errors="replace")
            # A span can cut out a single common word. Its own byte range,
            # not every other use of that word, is the witness.
            part = Part(id=key, kind=WHOLE, text=selected, start=0, end=len(selected.encode()),
                        quote=span, quoted=selected, value=selected, quoted_value=selected)
            rows.append(Parts(memory_id=key, revision_id=key, bearer=key, statement="",
                              parts=(part,)))
            targets.append(Target(bearer=key, part_ids=(key,), whole=True))
    independent = Before(Wish(tuple(targets), ()), tuple(rows), by_id=by_id)
    before = bind_selection(reading, independent, announced)
    if by_id or len(ids) != 1:
        return before
    # An opaque fallback discarded the parts. Preserve the two original
    # assertions for verification only, outside the sealed cut authority.
    for index, row in enumerate(before.rows):
        if (row.bearer == USER and row.parts and row.parts[0].kind == WHOLE
                and not row.sources and listed_values(row.statement)):
            for source in read_sources(writer, scope, ids, now=clock()):
                if source.revision_id == row.revision_id:
                    backed = replace(row, sources=source.quotes)
                    return replace(before, rows=(*before.rows[:index], backed,
                                                 *before.rows[index + 1:]))
    return before


def refused_outcome(refused: Refusal, surface: str, row_ref: str) -> Outcome:
    """Declarations from an aborted transaction are evidence of failure only."""
    witnesses = refused.remains or (RemainRef(surface, row_ref, refused.kind),)
    findings = tuple(map(_finding, witnesses))
    return judge_outcome(Wish((), ()), (), Observed(False, findings=findings))


def _finding(row: RemainRef) -> Finding:
    return Finding(row.surface, row.row_ref, row.kind, row.count, row.part_id, row.spans)


def readable_at(span: QuoteSpanV1) -> RemainRef:
    """That these words of a message can still be read."""
    return RemainRef(EVIDENCE, span.evidence_id, PublicRemainKind.READABLE.value,
                     spans=((span.byte_start, span.byte_end),))


def references(findings: Iterable[Finding | RemainRef]) -> tuple[RemainRef, ...]:
    """Keep private evidence, and the bytes it stands in, out of the public receipt."""
    return tuple(dict.fromkeys(RemainRef(row.surface, row.row_ref, row.kind, row.count,
                                         row.part_id)
                               for row in findings))


def places(
    writer: Writer, findings: Iterable[Finding | RemainRef], *, voted: bool = False,
) -> LeftOpen:
    """Where findings stand, for the account to decide (``forget.account.close``).

    One that names neither a memory nor a message is a check that gave no answer. The reading
    of a plan's parts says nothing beside completed votes (``voted``).
    """
    left: list[LeftV1] = []
    stop: Stop | None = None
    for row in findings:
        if not _names_a_place(row):
            if row.surface != _PLAN or not voted:
                stop = UNFINISHED
            continue
        why = {"tied": row.kind == "tied", "protected": row.kind == "protected",
               "unread": row.kind == PublicRemainKind.UNCHECKED.value, "lost": row.kind == BUNDLED,
               "own_day": row.kind == PublicRemainKind.OWN_DAY.value}
        if place := _shown(writer, row):
            left.extend(LeftV1.model_validate({**place, **at, **why}) for at in [
                {"byte_start": start, "byte_end": end}
                for start, end in _apart(row.spans)] or [{}])
        else:
            stop = UNFINISHED
    return LeftOpen(tuple(left), stop)


def _apart(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Byte ranges with those that overlap made one."""
    found: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if found and start < found[-1][1]:
            found[-1] = found[-1][0], max(end, found[-1][1])
        else:
            found.append((start, end))
    return found


def _shown(writer: Writer, row: Finding | RemainRef) -> dict[str, str]:
    """The memory or the message a finding is about: a version and a name stand for the memory
    that gives them, and Search shows a memory and a message under their own ids. Empty when
    the store has none."""
    ref = row.row_ref
    if row.surface == Surface.REVISION.value:
        head = writer.get_row("revision", ref)
        return {} if head is None else {"memory_id": str(head["memory_id"])}
    if row.surface == Surface.ENTITY_NAME.value:
        name = writer.get_row("entity_name", ref)
        return {} if name is None else {"memory_id": str(name["naming_memory_id"])}
    if row.surface in _MEMORIES or row.surface not in _MESSAGES and (
            writer.get_row("item", ref) is not None):
        return {"memory_id": ref}
    if row.surface in _MESSAGES or writer.get_row("evidence", ref) is not None:
        return {"evidence_id": ref}
    return {}


def _names_a_place(row: Finding | RemainRef) -> bool:
    """Whether a finding names a memory or a message, and not a whole surface or a hold of its
    own."""
    return _ID.fullmatch(row.row_ref) is not None and (
        row.surface in _MEMORIES or row.surface in _SHOWN
        or row.surface in _MESSAGES and row.kind != BUNDLED)


def verdict_places(writer: Writer, verdict: Veto) -> LeftOpen:
    """What the verdict hooks found. One that is not clear and names nothing gave no answer."""
    return places(writer, verdict.remains).joined(
        LeftOpen(stop=UNFINISHED if verdict.silent else None))


def told_remains(
    account: Account, findings: Iterable[Finding | RemainRef] = (),
) -> tuple[RemainRef, ...]:
    """The account's places as a receipt names them, with what ``findings`` say of each, and
    the checks that gave no answer."""
    findings = references(findings)
    known: dict[tuple[bool, str], list[RemainRef]] = {}
    for row in findings:
        known.setdefault((row.surface in _MEMORIES, row.row_ref), []).append(row)
    told: list[RemainRef] = []
    for place in account.left:
        surface = Surface.MEMORY_HEAD if place.memory_id else Surface.EVIDENCE
        key = place.memory_id or place.evidence_id or ""
        kind = PublicRemainKind.UNCHECKED.value if place.unread else place.kind
        told.extend([row for row in known.get((place.memory_id is not None, key), ())
                     if row.kind == kind] or [RemainRef(surface.value, key, kind)])
    unchecked = PublicRemainKind.UNCHECKED.value
    if account.unread:
        told.append(RemainRef(EVIDENCE, EVIDENCE, unchecked, account.unread))
    if account.reason == UNFINISHED or not told and not account.complete and not (
            account.search and account.search.near and not account.reason):
        told.extend([row for row in findings if not _names_a_place(row)]
                    or [NOT_CHECKED])
    return tuple(dict.fromkeys(told))


def answer_remains(remains: Sequence[RemainRef]) -> list[ForgetRemainV1]:
    """Hook remains as a forget answer names them, each once."""
    return [ForgetRemainV1(surface=remain.surface, row_ref=remain.row_ref,
                           kind=_remain_kind(remain.kind), count=remain.count,
                           part_id=remain.part_id)
            for remain in references(remains)[:MAX_REMAINS]]


def _remain_kind(kind: str) -> RemainKind:
    """A hook's remain kind as the answer names it; one the answer does not name is
    ``unchecked``."""
    return cast(RemainKind, kind) if kind in get_args(RemainKind) else "unchecked"


def _context(row: Parts) -> tuple[str | None, str | None]:
    return (next((p.value for p in row.parts if p.kind == RELATION), None),
            next((p.value for p in row.parts if p.kind == TIME), None))


def source_readings(rows: tuple[Parts, ...]) -> dict[tuple[str, int, str], Reading]:
    """Attribute only exact, unambiguous projections at the approved byte offset."""
    assigned: dict[tuple[str, int, str], Reading] = {}
    shared: set[tuple[str, int, str]] = set()
    for row in rows:
        relation, when = _context(row)
        for span, text in row.sources:
            key = (span.evidence_id, span.byte_start, text)
            if key in assigned or span.byte_end - span.byte_start != len(text.encode()):
                shared.add(key)
            assigned[key] = Reading(Surface.EVIDENCE.value, span.evidence_id, text,
                                    row.bearer, relation, span.byte_start, when)
    for key in shared:
        assigned.pop(key, None)
    return assigned


def _read(
    writer: Writer, scope: ScopeV1, rows: tuple[Parts, ...], clock: Callable[[], int],
    probes: Sequence[str],
) -> tuple[tuple[Reading, ...], tuple[str, ...]]:
    """Read the projections shared by the APIs, with no exemption for a picked row.

    List, Graph, History, Why and System rows project versions, names and
    supported quotes. Messages and session previews project continuous
    unheld pieces of those same sources. The held list shows locators only.
    Early parts and Search have their own readers. Never query a provider.
    """
    store = WriterStore(writer, clock, scope)
    search = store.search_probe

    def probe(key: str, values: Sequence[str]) -> Iterable[tuple[str, str]]:
        if search is None:
            return ()
        with gate_for(writer).verifying(scope.scope_id):
            return tuple(search(key, values))

    surfaces = StoreSurfaces(store, early_parts=store.early_texts,
                             search_probe=probe if search is not None else None, skip_missing=True)
    readings: list[Reading] = []
    supports = {part.quote.evidence_id for row in rows for part in row.parts if part.quote}
    attributed = source_readings(rows)
    owners: dict[str, str] = {}
    versions = {key: row for row in rows for key in (row.memory_id, row.revision_id)}
    contexts: dict[str, tuple[str | None, str | None]] = {}
    start = scope_seq(writer, scope)
    # System displays the session label on quoted lines. Use its post-turn
    # projection even if a pending erasure temporarily conceals every label.
    labels = stored_labels(writer, scope, pending=False)
    sessions: set[str] = set()
    for piece in surfaces.rows(scope.scope_kind, scope.scope_id, probes):
        if piece.surface == Surface.MEMORY_HEAD and piece.bearer:
            owners[piece.row_ref] = piece.bearer
        bearer = piece.bearer or owners.get(piece.row_ref)
        # Only a version that still shows the exact statement can supply
        # event context. A changed head with the same id must be read anew.
        if piece.surface in (Surface.MEMORY_HEAD, Surface.REVISION):
            version = versions.get(piece.row_ref)
            if version and version.statement == piece.text.partition(BARRIER)[0]:
                contexts[piece.row_ref] = _context(version)
        relation, when = contexts.get(piece.row_ref, (None, None))
        if piece.surface == Surface.EVIDENCE:
            if piece.session and piece.session not in sessions:
                sessions.add(piece.session)
                if label := labels(piece.session):
                    readings.append(Reading("session", piece.row_ref, label))
            # Keep byte coordinates even across withheld words. The reader
            # substitutes one barrier for each withheld byte. Keep joined
            # fields too, since a readable phrase may cross a part boundary.
            for i, (at, ref) in enumerate(piece.parts):
                if ref not in supports:
                    continue
                stop = piece.parts[i + 1][0] if i + 1 < len(piece.parts) else len(piece.text)
                body = piece.text[at:stop]
                offset = piece.byte_starts[i]
                readings.append(attributed.get((ref, offset, body)) or Reading(
                    piece.surface.value, ref, body, byte_start=offset))
            if len(piece.parts) == 1 and piece.row_ref in supports:
                continue
        low = 0
        for text in piece.text.split(BARRIER):
            high = low + len(text)
            if text:
                readings.append(Reading(
                    piece.surface.value, piece.row_ref, text, bearer, relation=relation,
                    time=when, parts=parts_between(piece.text, piece.places, low, high)))
            low = high + 1
    gaps = tuple(surface.value for surface in surfaces.unchecked)
    if scope_seq(writer, scope) != start:
        gaps += ("scope",)
    return tuple(readings), gaps


def _repeated_cuts(
    writer: Writer, scope: ScopeV1, rows: tuple[Parts, ...], selected: set[str],
    request: Requested, readings: tuple[Reading, ...],
) -> Iterable[Finding]:
    """A cut can remove a value once but leave it on a second quote of the same source.

    Require the entire content of the cut in the request, in a taken assertion
    and on the remaining quote and head. An unrelated use elsewhere is no proof.
    """
    def written(text: str) -> frozenset[str]:
        # Content terms fold case for recall. A repeated value in a second
        # assertion needs the same spelling in the original text as well.
        terms = content_terms(text)
        return frozenset(text[a:b] for token, a, b in token_spans(text, original=True)
                         if token in terms)

    cuts = [(part.quote.evidence_id, content_terms(part.quoted), written(part.quoted))
            for row in rows if not row.statement for part in row.parts
            if part.id in selected and part.quote and part.kind == WHOLE]
    if not cuts:
        return
    asked = content_terms(request.positive)
    sources = {(ref, values, words, row.bearer) for ref, values, words in cuts
               if values and values <= asked
               for row in rows if row.statement and any(p.id in selected for p in row.parts)
               and values <= content_terms(row.statement)}
    for ref, values, words, bearer in sources:
        bodies = [r for r in readings if r.surface == Surface.EVIDENCE.value
                  and r.row_ref == ref and r.byte_start is not None
                  and values <= content_terms(r.text)]
        if not bodies:
            continue
        candidates = {r.row_ref for r in readings if r.surface == Surface.MEMORY_HEAD.value
                      and r.bearer == bearer and values <= content_terms(r.text)}
        with writer.write_scope():
            for mid in sorted(candidates):
                item = writer.get_row("item", mid)
                if not item or item["scope_id"] != scope.scope_id:
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if not head or not head.get("snapshot"):
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if not values <= content_terms(snapshot.statement):
                    continue
                for span in snapshot.quote_spans:
                    if span.evidence_id != ref:
                        continue
                    for body in bodies:
                        offset = body.byte_start
                        if offset is None or span.byte_start < offset:
                            continue
                        raw = body.text.encode()[span.byte_start - offset:span.byte_end - offset]
                        text = raw.decode(errors="replace")
                        if values <= content_terms(text) and words <= written(text):
                            yield Finding(Surface.MEMORY_HEAD.value, mid, "readable")


def check_outcome(
    writer: Writer, scope: ScopeV1, wish: Wish, rows: tuple[Parts, ...], *,
    applied: bool, clock: Callable[[], int], remains: Iterable[RemainRef] = (),
    announced: frozenset[str] = frozenset(), blocked: bool = False,
    unchecked: bool = False, request: Requested | None = None, literal: str | None = None,
    linked: Iterable[tuple[str, str]] = (), refused: Set[str] = frozenset(),
) -> Outcome:
    """Judge once, after the sweep. No hook, count or worker can authorize success alone.

    A memory in ``refused`` stays on purpose. It is read whoever it is about, so that one
    that tells what was asked is found, and the account names it (``forget.account.close``).
    What only gives the day of what went as another fact's is handed on and judges nothing.
    """
    findings = tuple(map(_finding, remains))
    days = tuple(row for row in findings if row.kind == PublicRemainKind.OWN_DAY.value)
    findings = tuple(row for row in findings if row not in days)
    selected = {key for target in wish.targets for key in target.part_ids}
    probes = tuple(dict.fromkeys([
        *([literal] if literal else ()),
        *(sorted(request.listing.values) if request and request.listing else ()),
        *(value for target in wish.targets for value in target.values if value),
        *(part.value for row in rows for part in row.parts
          if part.id in selected and part.value),
    ]))
    try:
        readings, gaps = _read(writer, scope, rows, clock, probes)
        readings = tuple(
            replace(read, bearer=None, relation=None, time=None)
            if read.surface == Surface.MEMORY_HEAD.value and read.row_ref in refused else read
            for read in readings)
        if request:
            findings += tuple(_repeated_cuts(writer, scope, rows, selected, request, readings))
    except QuoteMemError as error:
        if error.code not in ("service_unhealthy", "index_rebuilding", "budget_exceeded",
                              "erasure_in_progress", "deadline_exceeded"):
            raise
        readings, gaps = (), ("scope",)
    witnesses = set(linked)
    if witnesses:
        findings += tuple(Finding(piece.surface, piece.row_ref, "readable")
                          for piece in readings if piece.surface == Surface.MEMORY_HEAD.value
                          and (piece.row_ref, piece.text) in witnesses)
    if literal:
        findings += tuple(found for piece in readings if token_contained(literal, piece.text)
                          for found in piece.finds((literal,)))
    if unchecked or blocked and all(row.kind == BUNDLED and row.row_ref in announced
                                    for row in findings):
        gaps += ("plan",)
    judged = judge_outcome(wish, rows, Observed(applied, readings, findings, announced, gaps),
                           request=request)
    return replace(judged, remains=(*judged.remains, *days))
