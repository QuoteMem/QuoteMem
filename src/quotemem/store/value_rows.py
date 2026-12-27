"""What one stored row becomes when the privacy data in it is removed for good.

A value is replaced by the mark of its kind (``core.privacy_words.MARKS``), or by a masked run
where the value is shorter than the mark (`stand`). Everything else of the row stays: its id,
dates, links, vector and quoted byte ranges. In a message what stands for a value has the
value's length in bytes, so every byte offset into the message stays right.

`message_after`, `version_after` and `stone_after` compute a row's new form, its sealed parts
opened, changed and sealed again. `check_removed` is the Writer's proof of it: outside the
marks every byte is the stored row's, and only the fields that repeat text differ
(``Writer.commit_removal``, the only place that writes such a row).

What a value is, a `Finder` says. The one of the product reads what the switch hides at Off
(``agent.kept_values``); nothing here reads a rule or a list of its own.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import pairwise
from typing import Any, Final, NamedTuple, Protocol, cast

from quotemem.core.entities import (
    SEALED_STATEMENT_PREFIX,
    MemorySnapshotV2,
    is_sealed_statement,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json, integrity_digest
from quotemem.core.privacy_words import MARKS, MASK
from quotemem.core.scrub import scrub_text
from quotemem.core.statement import canonical_statement, statement_digest, token_contained
from quotemem.core.tool_names import own_name
from quotemem.store.add_review import HeldReview
from quotemem.store.withheld_bytes import WithheldSeal, place_seal, restore, sealed_of

Row = dict[str, Any]

MAX_ROUNDS: Final = 8
"""How often one text is read again after its values were replaced. A value the rule sees only
once another one is gone is found then."""


class Found(NamedTuple):
    """One value of a text: its character range and the mark of its kind."""

    start: int
    end: int
    mark: str


class Finder(Protocol):
    """What says which characters of one user's texts are privacy data."""

    def find(self, text: str) -> Sequence[Found]:
        """The values in one text, in order and apart from each other."""
        ...

    def lists(self, text: str) -> bool:
        """Whether a text of a record holds one of the user's values, by the values alone."""
        ...


class RowFinder(Finder, Protocol):
    """A finder that knows which messages labelled a value."""

    def at(self, rows: Sequence[Row], *, body: str = "") -> Finder:
        """Restrict ambiguous matches to a message or the sources of one revision."""
        ...


# What stands for a value -----------------------------------------------------------------
def stand(value: str, mark: str, *, padded: bool) -> str:
    """What stands for ``value``: its mark, or a masked run where the mark is longer.

    ``padded`` keeps the value's length in bytes, with blanks before the mark. The masked run
    always has it.
    """
    size = len(value.encode("utf-8"))
    if len(value) >= len(mark):
        return " " * (size - len(mark)) + mark if padded else mark
    wide = len(MASK.encode("utf-8"))
    return MASK * (size // wide) + "*" * (size % wide)


_STAND: Final = re.compile(
    " *(?:" + "|".join(re.escape(mark) for mark in MARKS.values()) + ")|" + MASK + r"+\*{0,2}"
    r"|\*{1,2}")
"""Every form `stand` writes."""


def _cut(found: Sequence[Found], cuts: Sequence[int]) -> list[Found]:
    """``found`` with each value ended at a position of ``cuts`` and begun again there."""
    pieces: list[Found] = []
    for start, end, mark in found:
        inner = [start, *(cut for cut in cuts if start < cut < end), end]
        pieces.extend(Found(low, high, mark) for low, high in pairwise(inner))
    return pieces


def _replaced(text: str, found: Sequence[Found], *, padded: bool) -> str:
    parts: list[str] = []
    position = 0
    for start, end, mark in found:
        if start < position:
            raise QuoteMemError("parity_mismatch", "Two values of a text overlap")
        parts += text[position:start], stand(text[start:end], mark, padded=padded)
        position = end
    return "".join((*parts, text[position:]))


def cleared(text: str, finder: Finder) -> str:
    """A text without its values, each one read as its mark. Its length may change."""
    for _ in range(MAX_ROUNDS):
        found = finder.find(text)
        if not found:
            return text
        text = _replaced(text, found, padded=False)
    return text


def cleared_in_place(text: str, find: Callable[[str], Sequence[Found]],
                     cuts: Sequence[int]) -> str:
    """A text without the values ``find`` tells, of the same length in bytes. ``cuts`` are byte
    positions no replacement crosses: where a message was divided and where a hidden range
    begins or ends."""
    for _ in range(MAX_ROUNDS):
        found = find(text)
        if not found:
            return text
        starts = [len(text.encode("utf-8")[:cut].decode("utf-8")) for cut in cuts]
        text = _replaced(text, _cut(found, starts), padded=True)
    return text


# Messages --------------------------------------------------------------------------------
def runs_of(parts: Sequence[Row]) -> list[list[Row]]:
    """The active parts of one message in runs that follow each other without a gap: a value
    can lie over two parts, and never over one that is gone."""
    runs: list[list[Row]] = []
    for part in sorted(parts, key=lambda row: row["byte_start"]):
        if part["state"] != "active":
            continue
        if runs and runs[-1][-1]["byte_end"] == part["byte_start"]:
            runs[-1].append(part)
        else:
            runs.append([part])
    return runs


def message_after(seal: WithheldSeal, parts: Sequence[Row], values: RowFinder) -> list[Row]:
    """The parts of one message that hold a value, without it: their text, the words a hidden
    range keeps sealed, the reviews they carry, the speaker's name and the tool's."""
    changed: list[Row] = []
    beside = values.at(parts)
    for run in runs_of(parts):
        texts = [restore(seal, part) for part in run]
        first = run[0]["byte_start"]
        cuts = sorted({part["byte_start"] - first for part in run[1:]} | {
            edge - first for part in run for span in part["withheld_spans"]
            for edge in (span["byte_start"], span["byte_end"])})
        body = "".join(texts)
        finder = values.at(parts, body=body) if first == 0 else beside
        whole = cleared_in_place(body, finder.find, cuts).encode("utf-8")
        for part, text in zip(run, texts, strict=True):
            after = whole[part["byte_start"] - first:part["byte_end"] - first].decode("utf-8")
            row = _with_text(seal, part, text, after)
            row = _with_words(seal, row, beside)
            if row != part:
                changed.append(row)
    return changed


def _sealed_ranges(seal: WithheldSeal, row: Row) -> list[tuple[int, int]]:
    sealed = sealed_of(row)
    return [] if sealed is None else [(start, end) for start, end, _ in json.loads(
        seal.open(row["scope_id"], row["object_id"], sealed))]


def _with_text(seal: WithheldSeal, row: Row, before: str, after: str) -> Row:
    """A part whose received text ``before`` becomes ``after``: what a hidden range filled
    stays filled, and its words are sealed again as they read now."""
    if before == after:
        return row
    raw = after.encode("utf-8")
    base = cast(int, row["byte_start"])
    ranges = _sealed_ranges(seal, row)
    text = scrub_text(after, base, ranges) if ranges else after
    spans: list[Row] = [dict(span) for span in row["withheld_spans"]]
    old = before.encode("utf-8")
    for span in spans:
        low, high = span["byte_start"] - base, span["byte_end"] - base
        if span.get("review") and old[low:high] != raw[low:high]:
            # The refused statement is known by its digest alone; the words it was made of
            # stand for it, as they do for a repeated request.
            span["review"] = seal.seal_words(
                row["scope_id"], f'refused:{row["object_id"]}:{span["byte_start"]}',
                statement_digest(raw[low:high].decode("utf-8")))
    if ranges:
        spans = place_seal(spans, seal.seal(row["scope_id"], row["object_id"], canonical_json([
            [start, end, base64.b64encode(raw[start - base:end - base]).decode("ascii")]
            for start, end in ranges]).encode("utf-8")))
    return {**row, "text": text, "withheld_spans": spans,
            "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _with_words(seal: WithheldSeal, row: Row, finder: Finder) -> Row:
    """A part whose speaker, tool and carried reviews hold no value."""
    speaker = row["speaker_entity"]
    if speaker and finder.find(speaker):
        row = {**row, "speaker_entity": whole_mark(speaker, finder)}
    details = row["source_descriptor"]
    if not details:
        return row
    after = dict(details)
    tool = details.get("tool_name")
    if tool and not own_name(tool):
        named = f'tool:{row["object_id"]}'
        sealed = tool.startswith(SEALED_STATEMENT_PREFIX)
        words = seal.open_words(row["scope_id"], named, tool) if sealed else tool
        if finder.find(words):
            words = whole_mark(words, finder)
            after["tool_name"] = seal.seal_words(row["scope_id"], named, words) \
                if sealed else words
    if details.get("reviews"):
        after["reviews"] = [_review_after(seal, row, index, sealed, finder)
                            for index, sealed in enumerate(details["reviews"])]
    return row if after == details else {**row, "source_descriptor": after}


def _review_after(seal: WithheldSeal, row: Row, index: int, sealed: str,
                  finder: Finder) -> str:
    named = f'review:{row["object_id"]}:{index}'
    held = HeldReview.model_validate_json(seal.open_words(row["scope_id"], named, sealed))
    words = cleared(held.words, finder)
    tool = whole_mark(held.tool, finder)
    if (words, tool) == (held.words, held.tool):
        return sealed
    digest = held.digest if words == held.words else statement_digest(words)
    return seal.seal_words(row["scope_id"], named, HeldReview(
        words=words, tool=tool, digest=digest).model_dump_json())


def whole_mark(name: str, finder: Finder) -> str:
    """A name with each value read as its whole mark: a masked run is no name."""
    for _ in range(MAX_ROUNDS):
        found = finder.find(name)
        if not found:
            return name
        for start, end, mark in reversed(found):
            name = name[:start] + mark + name[end:]
    return name


# Memories --------------------------------------------------------------------------------
def statement_after(statement: str, finder: Finder) -> str:
    """A statement without its values. One that would be left without a letter or a digit
    reads the whole mark: a masked run alone is no statement."""
    after = cleared(statement, finder)
    if any(char.isalnum() for char in after):
        return canonical_statement(after)
    return canonical_statement(whole_mark(statement, finder))


def version_after(row: Row, finder: Finder) -> Row | None:
    """A memory's version without its values, or None when it holds none.

    A keyword and a name with a value go: neither can be a masked run, and a mark must never
    be read as a name, else two people would become one. The note of the version's own
    structure was made from the old sentence, so it goes with it.
    """
    before = row["snapshot"]
    if not before["statement"]:
        return None
    snapshot = dict(before)
    statement = statement_after(before["statement"], finder)
    snapshot["statement"] = statement
    snapshot["keywords"] = [word for word in before["keywords"] if not finder.find(word)]
    snapshot["naming"] = [
        entry for entry in before["naming"]
        if not finder.find(entry["name"]) and token_contained(entry["name"], statement)]
    if before["time_expr"].get("text"):
        snapshot["time_expr"] = {**before["time_expr"],
                                 "text": cleared(before["time_expr"]["text"], finder)}
    if snapshot == before:
        return None
    snapshot["statement_digest"] = statement_digest(statement)
    snapshot["embedding_input_digest"] = hashlib.sha256(statement.encode("utf-8")).hexdigest()
    snapshot.pop("structure", None)
    body = MemorySnapshotV2.model_validate(snapshot)
    return {**row, "snapshot": body.model_dump(mode="json"),
            "content_hash": str(integrity_digest(body))}


# Old forgets -----------------------------------------------------------------------------
def opened_stone(seal: WithheldSeal, row: Row) -> str:
    """The statement a tombstone keeps."""
    return seal.open_statement(row["scope_id"], row["object_id"], row["statement"]) \
        if is_sealed_statement(row["statement"], row["statement_digest"]) else row["statement"]


def stone_after(seal: WithheldSeal, row: Row, finder: Finder, tombstone_seq: int) -> Row | None:
    """A tombstone whose sealed statement holds no value, or None when it holds none."""
    before = opened_stone(seal, row)
    after = statement_after(before, finder)
    if after == before:
        return None
    return {**row, "statement": seal.seal_statement(row["scope_id"], row["object_id"], after),
            "statement_digest": statement_digest(after), "tombstone_seq": tombstone_seq}


# Fingerprints ----------------------------------------------------------------------------
def digests_gone(units: Iterable[tuple[str, Sequence[Row], Iterable[Row]]]) -> set[str]:
    """The plain digests lost by the whole scope. An ordinary message or a different
    revision can still have exactly the words that change elsewhere."""
    before, kept = set[str](), set[str]()
    for kind, rows, changed in units:
        after = {row["object_id"]: row for row in changed}
        for row in rows:
            replacement = after.get(row["object_id"])
            if replacement is not None:
                before.update(_fingerprints(kind, row))
            kept.update(_fingerprints(kind, replacement or row))
    return before - kept


def _fingerprints(kind: str, row: Mapping[str, Any]) -> tuple[str, ...]:
    """The plain digests a row keeps of its own text: whoever has the row's rest could try a
    short value out against one of them."""
    if kind == "evidence":
        return (cast(str, row["content_hash"]),)
    if kind != "revision" or not row["snapshot"]["statement"]:
        return ()
    snapshot = row["snapshot"]
    structure: Mapping[str, Any] = snapshot.get("structure") or {}
    return tuple(cast(str, digest) for digest in (
        row["content_hash"], snapshot["statement_digest"], snapshot["embedding_input_digest"],
        structure.get("binding")) if digest)


# The proof -------------------------------------------------------------------------------
def _only_marks(before: str, after: str) -> bool:
    """Whether ``after`` is ``before`` with some of its characters read as marks."""
    first, *others = _STAND.split(after)
    if before == after or not others:
        return before == after
    if not before.startswith(first):
        return False
    *inner, last = others
    position = len(first)
    for piece in inner:
        found = before.find(piece, position + 1)
        if found < 0:
            return False
        position = found + len(piece)
    return before.endswith(last) and position < len(before) - len(last)


def _same_bytes(before: str, after: str) -> bool:
    """Whether ``after`` has the length of ``before`` and differs from it only in marks."""
    old, new = before.encode("utf-8"), after.encode("utf-8")
    if len(old) != len(new):
        return False
    position = 0
    for mark in _STAND.finditer(after):
        start = len(after[:mark.start()].encode("utf-8"))
        if old[position:start] != new[position:start]:
            return False
        position = start + len(mark.group().encode("utf-8"))
    return old[position:] == new[position:]


def _refuse(reason: str) -> QuoteMemError:
    return QuoteMemError("immutable_field", reason)


def _others_equal(before: Mapping[str, Any], after: Mapping[str, Any],
                  fields: Iterable[str]) -> bool:
    named = set(fields)
    return {key: value for key, value in before.items() if key not in named} == {
        key: value for key, value in after.items() if key not in named}


_EVIDENCE_FIELDS: Final = ("text", "content_hash", "withheld_spans", "source_descriptor",
                           "speaker_entity")
_SNAPSHOT_FIELDS: Final = ("statement", "statement_digest", "embedding_input_digest", "keywords",
                           "naming", "time_expr", "structure")


def check_removed(kind: str, before: Mapping[str, Any], after: Mapping[str, Any], *,
                  seal: WithheldSeal) -> None:
    """Prove a row that `Writer.commit_removal` writes against its stored one: it differs only
    where a mark stands for something, in the fields that repeat text.

    Raises:
        QuoteMemError: ``immutable_field`` for any other difference, or for another kind.
    """
    check = _CHECKS.get(kind)
    if check is None:
        raise _refuse("A removal changes no row of this kind")
    check(before, after, seal)


def _check_part(before: Mapping[str, Any], after: Mapping[str, Any], seal: WithheldSeal) -> None:
    if before["state"] != "active" or not _others_equal(before, after, _EVIDENCE_FIELDS):
        raise _refuse("A removal changes only the words of an active message")
    words = restore(seal, after)
    if not _same_bytes(restore(seal, before), words):
        raise _refuse("A removal keeps every other byte of a message")
    ranges = _sealed_ranges(seal, cast(Row, after))
    if after["text"] != scrub_text(words, after["byte_start"], ranges) or (
            _sealed_ranges(seal, cast(Row, before)) != ranges) or [
        {key: value for key, value in span.items() if key not in ("sealed", "review")}
        for span in before["withheld_spans"]] != [
            {key: value for key, value in span.items() if key not in ("sealed", "review")}
            for span in after["withheld_spans"]]:
        raise _refuse("A removal shows and hides nothing of a message")
    if not _only_marks(before["speaker_entity"] or "", after["speaker_entity"] or ""):
        raise _refuse("A removal keeps the rest of a speaker's name")
    old, new = (cast(Row, row["source_descriptor"] or {}) for row in (before, after))
    if not _others_equal(old, new, ("tool_name", "reviews")) or (
            len(old.get("reviews") or ()) != len(new.get("reviews") or ())):
        raise _refuse("A removal keeps where a message came from")


def _check_version(before: Mapping[str, Any], after: Mapping[str, Any],
                   seal: WithheldSeal) -> None:
    del seal
    old, new = before["snapshot"], after["snapshot"]
    if not _others_equal(before, after, ("snapshot", "content_hash", "commit_seq")) or (
            not _others_equal(old, new, _SNAPSHOT_FIELDS)) or not new["statement"]:
        raise _refuse("A removal changes only the words of a memory")
    if not _only_marks(old["statement"], new["statement"]):
        raise _refuse("A removal keeps the rest of a memory's sentence")
    if [word for word in old["keywords"] if word in new["keywords"]] != new["keywords"] or [
            entry for entry in old["naming"] if entry in new["naming"]] != new["naming"]:
        raise _refuse("A removal adds no keyword and no name")
    if not _only_marks(old["time_expr"].get("text") or "", new["time_expr"].get("text") or ""):
        raise _refuse("A removal keeps the rest of a memory's time")


def _check_item(before: Mapping[str, Any], after: Mapping[str, Any], seal: WithheldSeal) -> None:
    del seal
    if not _others_equal(before, after, ("statement_digest", "commit_seq")):
        raise _refuse("A removal changes only the digest of a memory's head")


def _check_name(before: Mapping[str, Any], after: Mapping[str, Any], seal: WithheldSeal) -> None:
    del seal
    if not _others_equal(before, after, ("annotation_index", "commit_seq")):
        raise _refuse("A removal changes no name that stays")


def _check_stone(before: Mapping[str, Any], after: Mapping[str, Any], seal: WithheldSeal) -> None:
    if not _others_equal(before, after, ("statement", "statement_digest", "tombstone_seq")):
        raise _refuse("A removal changes only the words of a forget")
    old, new = opened_stone(seal, cast(Row, before)), opened_stone(seal, cast(Row, after))
    if not _only_marks(old, new) or statement_digest(new) != after["statement_digest"]:
        raise _refuse("A removal keeps the rest of a forgotten sentence")


_CHECKS: Final[Mapping[str, Callable[
    [Mapping[str, Any], Mapping[str, Any], WithheldSeal], None]]] = {
        "evidence": _check_part, "revision": _check_version, "item": _check_item,
        "entity_name": _check_name, "tombstone": _check_stone}
