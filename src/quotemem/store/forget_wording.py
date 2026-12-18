"""The forget owner's admission of a plan's rewordings."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from quotemem.core import controls
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute_reworded,
    breed_remainder,
    detail_request,
    existence_leads,
    names_only,
    owned,
    quote_ranges,
)
from quotemem.core.forget_reword import (
    Projection,
    code_forms,
    forgotten_values,
    keeps_predicate,
    left_out,
    linked_projection,
    member_removed,
    reworded_statement,
    shows,
    value_pattern,
)
from quotemem.core.forget_state import ForgetRewordV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.privacy import clause_words, english, shown_terms, support_words, unshown_names
from quotemem.core.readability import Readability
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import canonical_statement, own_token, token_seq
from quotemem.forget.remainders import shared_role_terms
from quotemem.forget.substitute import Replace, substituted
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import forgotten_keywords, possession_entailed
from quotemem.store.forget_owner_base import ForgetOwnerBase
from quotemem.store.indexed import EvidenceRows
from quotemem.store.withheld_bytes import original_row, original_rows
from quotemem.store.writer import Writer


def add_report_digest(writer: Writer, scope_id: str, request_id: str) -> ContentBindingDigest:
    """Bind the request ranges the service and the writer use for the same Add."""
    return writer.bind_content(controls.HANDLED_PURPOSE, {"scope": scope_id, "add": request_id})


def command_spans(txn: TxnRows, spans: Sequence[QuoteSpanV1]) -> set[QuoteSpanV1]:
    """Only complete recorded commands, never their replacements or neighbouring facts.

    A command is withheld with the sources of an edit. Its words can
    describe what the person wants to keep, too. The edit's seed and
    the original fact still determine what the survivor must omit.
    """
    stored = txn.writer.get_control(f"forget_add:{txn.scope_id}")
    if stored is None:
        return set()
    ranges = {(entry.add, part.ordinal): part.requests
              for entry in controls.ForgetAddV1.model_validate(stored["value"]).entries
              for part in entry.parts if part.requests}
    commands: set[QuoteSpanV1] = set()
    for span in spans:
        row = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
        if (row is None or row["kind"] != "user_message" or row["role"] != MESSAGE_ROLE_USER
                or row["speaker_entity"] not in (None, USER) or row["scope_id"] != txn.scope_id):
            continue
        key = add_report_digest(txn.writer, txn.scope_id, row["request_id"])
        if any(request.start == span.byte_start and request.end == span.byte_end
               for request in ranges.get((key, row["ordinal"]), ())):
            commands.add(span)
    return commands


class OwnerWording(ForgetOwnerBase):
    """The admission of the rewordings a forget plan writes."""

    def _admit_wording(
        self, txn: TxnRows, read: Readability, wording: ForgetRewordV1,
        forgotten: _Forgotten, statements: Sequence[str],
    ) -> tuple[str, ...] | None:
        """The keywords a memory reworded as ``wording`` keeps when the rewording may be
        written now, else None. The confirmation's forget checks it as the
        prepare did (``admit_rewordings``), against what it withholds and what its tombstones
        say, which the prepare's read of every forget of the plan contains:

        * the memory's head still states what the rewording was planned from, no
          ``corrects_history`` row targets it, it has no sensitivity class and the new
          statement's vector is in its embedding space;
        * every span of the support is readable and lies in a quote of one of its versions,
          or in the readable bytes such a quote reaches in its Evidence sentence (`_reach`:
          "in Lisbon" of "My friend Marcus is a chef in Lisbon." past the quote "Marcus is a
          chef");
        * the new statement shows no word of what the forget withholds or of what its
          tombstones say of it (``_forgotten_terms``), but the tie it names the bearer by,
          which no forgotten statement but one tying the name states ("Sofia is the user's
          wife." for "the user's wife"); without a tie it restates no forgotten possession;
        * it keeps the statement's predicate and other arguments (``keeps_predicate``);
        * no text of the support shows a forgotten word or a form of what the new statement
          leaves out (`left_out`, "Luo Xiaodong" beside a forgotten "罗晓东"), and each group
          carries what the new statement says besides the tie (`_carried`).

        Its keywords are the planned ones the head still has, less every one showing a
        forgotten word."""
        item = txn.get("item", wording.memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        if item is None or head is None or txn.links_to("corrects_history", head["object_id"]):
            return None
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        # A sensitive head keeps its classification. Permit only a recomputed
        # member deletion or a linked replacement on its own surviving quote.
        if (snapshot.erased or snapshot.sensitivity_classes and member_removed(
                    snapshot.statement, wording.statement) is None
                and not linked_support(txn, snapshot, wording, statements)
                or snapshot.statement_digest != wording.base_digest
                or snapshot.embedding_space != wording.embedding_space
                or len(snapshot.embedding) != len(wording.embedding) or not wording.support):
            return None
        quotes = [span for revision in self._revisions(txn, wording.memory_id)
                  for span in MemorySnapshotV2.model_validate(revision["snapshot"]).quote_spans]
        def inside(span: QuoteSpanV1, within: Sequence[QuoteSpanV1]) -> bool:
            return any(span.evidence_id == quote.evidence_id and quote.byte_start
                       <= span.byte_start and span.byte_end <= quote.byte_end
                       for quote in within)

        # What the quotes reach is read only for a span past them (a substitution has none).
        if not all(read.p_span(span) and (inside(span, quotes) or inside(span, [
                piece for quote in quotes for piece in _reach(txn, read, quote)]))
                for group in wording.support for span in group):
            return None
        if projected_support(txn, snapshot, wording, forgotten):
            return ()
        if independent_support(txn, snapshot, wording, forgotten):
            return tuple(word for word in snapshot.keywords if word in wording.keywords
                         and shows(wording.statement, word))
        if wording.statement == snapshot.statement:
            return _unchanged_support(
                txn, snapshot, wording, forgotten, statements, quotes)
        if wording.substitution is not None:
            # A rewording by span substitution is the head less recorded spans, each replaced
            # by a placeholder of the closed table: it is recomputed from the head and admitted
            # only when equal, never read by word. It keeps no keyword: a keyword may show
            # what the forget withholds.
            replaced = [Replace(start, end, key) for start, end, key in wording.substitution]
            return () if substituted(snapshot.statement, replaced) == wording.statement else None
        shown = shown_terms if forgotten.any_script else support_words
        words = self._wording_words(snapshot.statement, wording, forgotten)
        if words is None:
            return None
        words -= shared_role_terms(snapshot, wording.statement, read,
                                   lambda span: _quoted_text(txn, span),
                                   any_script=forgotten.any_script, support=wording.support)
        # Besides what it leaves out by rule, it drops only words the forget withholds (a
        # lowercase name: "bob" of "The user took the user's cat bob to the vet yesterday."),
        # or a phrase naming forgotten values as replaced, whole (`_contrast_values`).
        kept = set(token_seq(wording.statement))
        tail = bool(_contrast_values(snapshot.statement, wording, forgotten))
        removed = [*left_out(snapshot.statement, wording.statement), *(
            token for token in token_seq(snapshot.statement)
            if token not in kept and (tail or shown(token) & words))]
        # A colour or a breed left out of the thing it describes keeps the
        # statement's predicate by the rule that wrote it (`attribute_reworded`).
        attributed = attribute_reworded(snapshot.statement, wording.statement)
        if shown(wording.statement) & words or (wording.tie is None and any(
                possession_entailed(statement, wording.statement, modifier=forgotten.modifier)
                for statement in forgotten.statements)) or (attributed is None and not (
                    keeps_predicate(snapshot.statement, wording.statement, wording.tie,
                                    removed))):
            return None
        probe = _probe(wording, snapshot.statement)
        forms = [value_pattern(form) for form in left_out(snapshot.statement, wording.statement)]
        # A group of the head's own, untouched, carries what the head said; the rewording
        # only stands a tie or a kind for what it leaves out (``keeps_predicate``).
        own = {frozenset((span.evidence_id, span.byte_start, span.byte_end)
                         for span in (snapshot.quote_spans[index] for index in group))
               for group in snapshot.support_groups}
        ever = " ".join(text for span in quotes if (text := _quoted_text(txn, span)) is not None)
        texts: list[str] = []
        for group in wording.support:
            quoted = [_quoted_text(txn, span) for span in group]
            if any(text is None or shown(text) & words or any(
                    form.search(text) for form in forms) or (
                        attributed is not None and quote_ranges(text, attributed[1], attributed[0]))
                    for text in quoted):
                return None
            whole = frozenset((span.evidence_id, span.byte_start, span.byte_end)
                              for span in group) in own or (
                attributed is not None and attributed[0].aspect == "breed"
                and names_only(wording.statement, attributed[0])
                and _breed_group(txn, snapshot, attributed, wording.statement, group))
            if not whole and not _carried(
                    probe, [text for text in quoted if text is not None],
                    any_script=forgotten.any_script, given=snapshot.statement, ever=ever):
                return None
            texts += [text for text in quoted if text is not None]
        keywords = [word for word in wording.keywords
                    if word in snapshot.keywords and not shown(word) & words]
        dropped = forgotten_keywords(wording.statement, keywords, statements, texts)
        return tuple(word for word in keywords if word not in dropped)


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.store.forget_run import _contrast_values, _Forgotten, _probe, _quoted_text, _reach


def projected_support(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1, forgotten: _Forgotten,
) -> bool:
    """Check the cut against its original user bytes and the actual withholding."""
    if wording.substitution is not None or wording.tie is not None:
        return False
    if len(forgotten.statements) != 1 or not snapshot.quote_spans:
        return False
    claim, = forgotten.statements
    request, sep, _ = claim.partition(" — ")
    if not sep:
        return False
    span = snapshot.quote_spans[0]
    source = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
    if (source is None or source["role"] != MESSAGE_ROLE_USER
            or source["speaker_entity"] not in (None, USER) or source["kind"] != "user_message"
            or source["scope_id"] != txn.scope_id):
        return False
    cut = forgotten.projections.get(snapshot.statement_digest)
    return (cut is not None and cut.removed.evidence_id == span.evidence_id
            and cut.statement == wording.statement and cut.claim(request) == claim
            and wording.support == (cut.support,) and any(
                part["byte_start"] <= cut.removed.byte_start and
                part["byte_end"] >= cut.removed.byte_end for part in source["withheld_spans"]))


def update_targets(txn: TxnRows, revision: str) -> list[str]:
    """The predecessor IDs explicitly linked to this update revision."""
    return [link["target_key"] for link in txn.links_of(revision)
            if link["link_type"] == "supersedes" and link["relation"] == "update"]


def update_prior(txn: TxnRows, memory_id: str, digest: str) -> str | None:
    """Supplementary evidence can leave the same assertion on a newer revision."""
    item = txn.get("item", memory_id)
    revision = item["current_revision_id"] if item else None
    while revision:
        row = txn.get("revision", revision)
        if (not row or row["memory_id"] != memory_id or
                MemorySnapshotV2.model_validate(row["snapshot"]).statement_digest != digest):
            break
        if ids := update_targets(txn, revision):
            return ids[0] if len(ids) == 1 else None
        revision = row["previous_revision_id"]
    return None


_UPDATE_STATES = ("superseded", "active")


def linked_support(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1,
    statements: Sequence[str], planned: Sequence[QuoteSpanV1] = (),
) -> bool:
    """Recompute an update's surviving clause from both heads and the actual cut."""
    if wording.tie or wording.substitution or snapshot.statement_digest != wording.base_digest:
        return False
    item = txn.get("item", wording.memory_id)
    prior = update_prior(txn, wording.memory_id, wording.base_digest)
    previous = txn.get("item", prior) if prior else None
    if not item or not previous or (
            previous["lifecycle_state"], item["lifecycle_state"]) != _UPDATE_STATES:
        return False
    head = txn.get("revision", previous["current_revision_id"])
    if not head:
        return False
    old = MemorySnapshotV2.model_validate(head["snapshot"])
    if (old.entity_id != snapshot.entity_id or old.statement not in statements
            or len(old.quote_spans) != 1):
        return False
    quotes = snapshot.quote_spans
    cut = linked_projection(old.statement, _quoted_text(txn, old.quote_spans[0]) or "",
                            snapshot.statement, quotes,
                            [_quoted_text(txn, q) or "" for q in quotes])
    return cut is not None and _cut_stands(txn, wording, cut, planned)


def contrasted_support(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1, forgotten: _Forgotten,
    planned: Sequence[QuoteSpanV1] = (),
) -> bool:
    """Recompute the surviving clause of a memory that names a forgotten fact's value as no
    longer the case, with no link between the two: the fact's statement and its sentence,
    withheld or tombstoned, stand for the prior head of `linked_support`."""
    if wording.tie or wording.substitution or snapshot.statement_digest != wording.base_digest:
        return False
    quotes = snapshot.quote_spans
    texts = [_quoted_text(txn, quote) or "" for quote in quotes]
    sources = (*forgotten.said, *forgotten.statements)
    return any(cut is not None and _cut_stands(txn, wording, cut, planned)
               for statement in forgotten.statements for said in sources
               for cut in [linked_projection(
                   statement, said, snapshot.statement, quotes, texts)])


def _cut_stands(
    txn: TxnRows, wording: ForgetRewordV1, cut: Projection, planned: Sequence[QuoteSpanV1],
) -> bool:
    """Whether ``wording`` is what ``cut`` leaves of the user's own words, all it removes
    withheld."""
    if cut.statement != wording.statement or wording.support != (cut.support,):
        return False
    source = original_row(lambda: txn.writer, txn.get("evidence", cut.removed.evidence_id))
    if (source is None or source["role"] != MESSAGE_ROLE_USER
            or source["speaker_entity"] not in (None, USER) or source["kind"] != "user_message"
            or source["scope_id"] != txn.scope_id):
        return False
    if planned:
        return all(any(q.evidence_id == part.evidence_id and q.byte_start <= part.byte_start
                       and q.byte_end >= part.byte_end for q in planned) for part in cut.cuts)
    return all(any(q["byte_start"] <= part.byte_start and q["byte_end"] >= part.byte_end
                   for q in source["withheld_spans"]) for part in cut.cuts)


def independent_support(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1, forgotten: _Forgotten,
    planned: Sequence[QuoteSpanV1] = (),
) -> bool:
    """Recheck the Add's independent quote at preview and at write.

    The old and new assertions can share every predicate word. Require the
    actual request in this quote's Add, its asked bytes withheld,
    and either the admitted statement, its checked cut or the quote itself.
    """
    if (linked_support(txn, snapshot, wording, forgotten.statements, planned)
            or contrasted_support(txn, snapshot, wording, forgotten, planned)):
        return True
    if len(wording.support) != 1 or len(wording.support[0]) != 1:
        return False
    span = wording.support[0][0]
    if not any(q.evidence_id == span.evidence_id and q.byte_start <= span.byte_start
               and span.byte_end <= q.byte_end for q in snapshot.quote_spans):
        return False
    row = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
    if (row is None or row["role"] != MESSAGE_ROLE_USER
            or row["speaker_entity"] not in (None, USER) or row["kind"] != "user_message"
            or row["scope_id"] != txn.scope_id):
        return False
    stored = txn.writer.get_control(f"forget_add:{txn.scope_id}")
    if stored is None:
        return False
    key = add_report_digest(txn.writer, txn.scope_id, row["request_id"])
    entry = next((e for e in controls.ForgetAddV1.model_validate(stored["value"]).entries
                  if e.add == key), None)
    if entry is None:
        return False
    ranges = {part.ordinal: part.requests for part in entry.parts}
    if row["ordinal"] not in ranges or any(
            request.start < span.byte_end and span.byte_start < request.end
            for request in ranges[row["ordinal"]]):
        return False
    # The request and its replacement can be separate messages. Resolve
    # message-relative offsets on the request's own evidence, including
    # pending withholdings in the preview transaction.
    targets: list[str] = []
    query = EvidenceRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id,
                         session_id=row["session_id"], request_id=row["request_id"])
    for source in original_rows(txn.writer, txn.pages(query)):
        requests = ranges.get(source["ordinal"])
        if (not requests or source["role"] != MESSAGE_ROLE_USER
                or source["speaker_entity"] not in (None, USER)
                or source["kind"] != "user_message"):
            continue
        key_id = source["object_id"]
        current = original_row(lambda: txn.writer, txn.get("evidence", key_id))
        if current is None:
            continue
        for request in requests:
            for start, end in request.asked:
                value = _quoted_text(txn, QuoteSpanV1(
                    evidence_id=key_id, byte_start=start, byte_end=end))
                if not value:
                    continue
                if not (any(q.evidence_id == key_id and q.byte_start <= start
                            and end <= q.byte_end for q in planned)
                        if planned else any(s["byte_start"] <= start and end <= s["byte_end"]
                                           for s in current["withheld_spans"])):
                    return False
                targets.append(value)
    text = _quoted_text(txn, span)
    if not targets or not text:
        return False
    values = {*targets, *forgotten_values(snapshot.statement, targets)}
    if any(shows(piece, value) or code_forms(value, piece)
           for piece in (text, wording.statement) for value in values):
        return False
    if not any(shows(source, value) or code_forms(value, source)
               for value in values for source in (*forgotten.statements, *forgotten.said)):
        return False
    try:
        if wording.statement == canonical_statement(text):
            return True
    except ValueError:
        return False
    if wording.statement != snapshot.statement:
        cut = reworded_statement(snapshot.statement, names={}, values=values)
        if cut is None or cut[0] != wording.statement:
            return False
    original = " ".join(_quoted_text(txn, q) or "" for q in snapshot.quote_spans)
    return _carried(wording.statement, [text], any_script=forgotten.any_script,
                    given=snapshot.statement, ever=original)


def _shared_cut_value(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1, forgotten: _Forgotten,
) -> str | None:
    """Identify a withheld value from the actual edit on a shared quote.

    The claim may use a different language from the source. A sibling's
    recomputed cut can supply the value only on this exact partition of
    the unchanged head's own quote. Its remaining words still need support.
    """
    if (len(forgotten.statements) != 1 or len(snapshot.quote_spans) != 1
            or wording.tie is not None or not forgotten.projections):
        return None
    claim, = forgotten.statements
    request, sep, _ = claim.partition(" — ")
    span, = snapshot.quote_spans
    source = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
    if (not sep or source is None or source["role"] != MESSAGE_ROLE_USER
            or source["speaker_entity"] not in (None, USER) or source["kind"] != "user_message"
            or source["scope_id"] != txn.scope_id):
        return None
    for cut in forgotten.projections.values():
        removed = cut.removed
        if (removed.evidence_id != span.evidence_id or cut.claim(request) != claim
                or wording.support != (cut.support,) or cut.told_by(snapshot.statement)
                or shows(snapshot.statement, cut.value)):
            continue
        pieces = sorted((*cut.support, removed), key=lambda part: part.byte_start)
        if (pieces[0].byte_start == span.byte_start and pieces[-1].byte_end == span.byte_end
                and all(p.evidence_id == span.evidence_id for p in pieces)
                and all(a.byte_end == b.byte_start for a, b in pairwise(pieces))
                and any(part["byte_start"] <= removed.byte_start and
                        part["byte_end"] >= removed.byte_end for part in source["withheld_spans"])):
            return cut.value
    return None


def _unchanged_support(
    txn: TxnRows, snapshot: MemorySnapshotV2, wording: ForgetRewordV1,
    forgotten: _Forgotten, statements: Sequence[str], quotes: Sequence[QuoteSpanV1],
) -> tuple[str, ...] | None:
    """Validate an unchanged successor on its independently bound readable support."""
    forms = [value_pattern(value) for old in forgotten.statements
             for value in left_out(old, snapshot.statement)]
    if not forms:
        explicit = [value_pattern(value) for old in forgotten.statements
                    if (detail := detail_request(old)) is not None
                    and owned(snapshot.statement, detail) for value in detail.claimed]
        forms = [form for form in explicit
                 if any(form.fullmatch(piece.strip()) for piece in forgotten.said)]
    if not forms:
        shared = _shared_cut_value(txn, snapshot, wording, forgotten)
        if shared is None:
            return None
        forms = [value_pattern(shared)]
    shown = shown_terms if forgotten.any_script else support_words
    held = forgotten.terms if forgotten.any_script else forgotten.words
    if shown(snapshot.statement) & held:
        return None
    original = " ".join(text for span in quotes if (text := _quoted_text(txn, span)) is not None)
    texts: list[str] = []
    for group in wording.support:
        parts: list[str] = []
        for span in group:
            piece = _quoted_text(txn, span)
            if piece is None or shown(piece) & held or any(form.search(piece) for form in forms):
                return None
            parts.append(piece)
        if not _carried(snapshot.statement, parts, any_script=forgotten.any_script,
                        given=snapshot.statement, ever=original):
            return None
        texts.extend(parts)
    dropped = forgotten_keywords(snapshot.statement, snapshot.keywords, statements, texts)
    return tuple(keyword for keyword in snapshot.keywords if keyword not in dropped)


def _carried(statement: str, quoted: Sequence[str], *, any_script: bool,
             given: str = "", ever: str = "") -> bool:
    """Whether whole readable quotes carry what a statement says (as ``trimmed_support`` reads
    a kept part): an English statement over quotes in another script needs only its own Han
    words and the names it gives in them, but those the quotes' own wording ``given`` already
    gave on them ("Tai Chi" over "太极拳"); any other needs every word in them."""
    if not statement or not quoted:
        return False
    if any_script and english(statement) and not all(text.isascii() for text in quoted):
        needed = {word for word in clause_words(statement) if own_token(word)}
        return needed <= clause_words(" ".join(quoted)) and not unshown_names(
            statement, [*quoted, given])
    read = clause_words if any_script else support_words
    # A word the head said that none of its quotes ever showed as written (a romanised or
    # translated place, "Huangshan" for "黄山") is not asked of the kept parts.
    unshowable = read(given) - read(ever) if given and ever else frozenset[str]()
    return read(statement) - unshowable <= read(" ".join(quoted))


def _breed_group(txn: TxnRows, snapshot: MemorySnapshotV2,
                 attributed: tuple[DetailRequest, list[str]], reworded: str,
                 group: Sequence[QuoteSpanV1]) -> bool:
    """Whether a support group is a group of the head's own cut to the runs its quotes keep
    around a breed (`_breed_groups`), or a part saying the user has the thing (``"my"`` of
    "Biscuit is my corgi", `existence_leads`): what the head said, less the breed."""
    keys = frozenset((span.evidence_id, span.byte_start, span.byte_end) for span in group)
    for quote in snapshot.quote_spans:
        text = _quoted_text(txn, quote)
        if text is None or not text.isascii():
            return False
    for index_group in snapshot.support_groups:
        cut: set[tuple[str, int, int]] = set()
        for index in index_group:
            quote = snapshot.quote_spans[index]
            text = _quoted_text(txn, quote) or ""
            runs = breed_remainder(text, attributed[1], attributed[0]) or []
            cut |= {(quote.evidence_id, quote.byte_start + len(text[:start].encode("utf-8")),
                     quote.byte_start + len(text[:end].encode("utf-8"))) for start, end in runs}
        if cut and keys == frozenset(cut):
            return True
    leads = {(quote.evidence_id, quote.byte_start + len(text[:start].encode("utf-8")),
              quote.byte_start + len(text[:end].encode("utf-8")))
             for quote in snapshot.quote_spans
             if (text := _quoted_text(txn, quote)) is not None
             for start, end in existence_leads(text, reworded, attributed[1],
                                               attributed[0]) or ()}
    return bool(keys) and keys <= leads
