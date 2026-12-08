"""The forget owner's admission of a plan's rewordings."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Sequence

from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute_reworded,
    breed_remainder,
    existence_leads,
    names_only,
    quote_ranges,
)
from quotemem.core.forget_reword import keeps_predicate, left_out, value_pattern
from quotemem.core.forget_state import ForgetRewordV1
from quotemem.core.privacy import clause_words, english, shown_terms, support_words, unshown_names
from quotemem.core.readability import Readability
from quotemem.core.statement import own_token, token_seq
from quotemem.forget.substitute import Replace, substituted
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import forgotten_keywords, possession_entailed
from quotemem.store.forget_owner_base import ForgetOwnerBase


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
        * every span of the support is readable and lies in a quote of one of its versions;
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
        if (snapshot.erased or snapshot.sensitivity_classes
                or snapshot.statement_digest != wording.base_digest
                or snapshot.embedding_space != wording.embedding_space
                or len(snapshot.embedding) != len(wording.embedding) or not wording.support):
            return None
        quotes = [span for revision in self._revisions(txn, wording.memory_id)
                  for span in MemorySnapshotV2.model_validate(revision["snapshot"]).quote_spans]
        if not all(read.p_span(span) and any(
                span.evidence_id == quote.evidence_id and quote.byte_start <= span.byte_start
                and span.byte_end <= quote.byte_end for quote in quotes)
                for group in wording.support for span in group):
            return None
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
from quotemem.store.forget_run import _contrast_values, _Forgotten, _probe, _quoted_text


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
