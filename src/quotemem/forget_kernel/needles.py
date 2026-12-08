"""A plan's needles: the exact bytes it takes, classed, sealed and opened.

A needle's class follows from its bytes and its source, never from its meaning:
- ``S``: a secret value; a withheld or quoted span of at least 24 characters; a span or value
  of at least 8 folded characters holding ``@`` or at least 4 digits.
- ``G``: everything else, including every statement, name and sub-needle.

Sub-needles split a name row or a secret value at runs of letters and numbers; they are always
``G`` and never come from statements or spans. The stored form (`NeedleSetV1`) keeps each
needle sealed with AES-256-GCM under a key derived (HKDF-SHA256) from the store's key, bound to
the plan and the needle id.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, Final, cast

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.forget_kernel.api import (
    Needle,
    NeedleClass,
    NeedleKind,
    NeedleSetV1,
    NeedleSpec,
    SealedNeedleV1,
    ValueType,
)
from quotemem.forget_kernel.surfaces import KernelStore, RowKind, withheld_text
from quotemem.forget_kernel.views import (
    BARRIER,
    DIGIT_JOINERS,
    digit_value,
    fold,
    is_letter_number,
    numeric_cover,
)

BindContent = Callable[[str, object], object]
"""The Writer's tenant-keyed digest (``Writer.bind_content``)."""

KEY_PURPOSE: Final = "forget-needles-key"
HKDF_INFO: Final = b"quotemem forget needles v1"
MIN_S_SPAN: Final = 24
MIN_S_VALUE: Final = 8
MIN_S_DIGITS: Final = 4
MIN_SUB: Final = 3
MIN_SUB_WIDE: Final = 2
_AT: Final = "@"
_DASH: Final = "-"
_VERSION_KEY: Final = "v"
_UTF8: Final = "utf-8"
_VALUE_KINDS: Final = frozenset({NeedleKind.SPAN, NeedleKind.VALUE})
_SUB_KINDS: Final = frozenset({NeedleKind.NAME, NeedleKind.SECRET})
_NONCE_BYTES: Final = 12
_SALT_BYTES: Final = 16


def _key(bind_content: BindContent) -> AESGCM:
    material = str(bind_content(KEY_PURPOSE, {_VERSION_KEY: 1})).encode(_UTF8)
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO)
    return AESGCM(derived.derive(material))


def _aad(plan_ref: str, needle_id: str) -> bytes:
    return f"{plan_ref}\n{needle_id}".encode()


def _valued(folded: str) -> bool:
    """A value that reads as an identifier: an address, or a number of at least
    `MIN_S_DIGITS` digits (a code, a phone, an account). A few digits in words ("3-year-old",
    ``KX19 BHT``) are shared by other facts too, so such a value is general."""
    return len(folded) >= MIN_S_VALUE and (
        _AT in folded
        or sum(digit_value(char) is not None for char in folded) >= MIN_S_DIGITS)


def _number_runs(text: str) -> Iterator[str]:
    """Each number of ``text`` with its group joiners (a space, dash, dot or slash between
    two digits, as the digits view reads one number): ``0113 4960913``, ``40-47-84``."""
    index, size = 0, len(text)
    while index < size:
        if digit_value(text[index]) is None:
            index += 1
            continue
        start = end = index
        while end < size and (digit_value(text[end]) is not None or (
                text[end] in DIGIT_JOINERS and end + 1 < size
                and digit_value(text[end + 1]) is not None
                and digit_value(text[end - 1]) is not None)):
            end += 1
        yield text[start:end]
        index = end


def text_values(text: str) -> Iterator[tuple[NeedleKind, str]]:
    """The specific values a taken text holds, as needles to arm: every secret the service's
    detectors recognize (``SECRET``), and every token or number that reads as an identifier
    (``VALUE``: an address, or at least `MIN_S_DIGITS` digits in `MIN_S_VALUE` characters).
    A word without digits or an ``@`` is never a value, so no name is."""
    from quotemem.agent.secrets import (
        candidate_tokens,
        normalize_value,
        secret_spans,
        span_values,
    )

    seen: set[str] = set()
    for _kind, value in span_values(text, secret_spans(text)):
        if value not in seen:
            seen.add(value)
            yield NeedleKind.SECRET, value
    tokens = [normalize_value(text[low:high]) for low, high in candidate_tokens(text)]
    for value in (*tokens, *(_number_runs(text))):
        if value not in seen and _valued(fold(value).strip(" ")):
            seen.add(value)
            yield NeedleKind.VALUE, value


def needle_class(text: str, kind: NeedleKind) -> NeedleClass:
    """The class of a needle of ``kind`` holding ``text``."""
    kind = NeedleKind(kind)
    if kind is NeedleKind.SECRET:
        return NeedleClass.S
    if kind not in _VALUE_KINDS:
        return NeedleClass.G
    folded = fold(text).strip(" ")
    if kind is NeedleKind.SPAN and len(folded) >= MIN_S_SPAN:
        return NeedleClass.S
    return NeedleClass.S if _valued(folded) else NeedleClass.G


def value_type(text: str, kind: NeedleKind) -> ValueType:
    """``amount`` or ``date`` when a span or value is wholly a number or a date."""
    kind = NeedleKind(kind)
    if kind not in _VALUE_KINDS:
        return ValueType.TEXT
    values, covered = numeric_cover(text)
    if not values or not covered:
        return ValueType.TEXT
    return ValueType.DATE if any(_DASH in value for value in values) else ValueType.AMOUNT


def sub_texts(text: str) -> Iterator[str]:
    """The runs of letters and numbers of a name row or a secret value, when there are
    several; a run is kept at 3 characters, or 2 when it holds a non-ASCII character."""
    runs: list[str] = []
    current: list[str] = []
    for char in text:
        if is_letter_number(char):
            current.append(char)
        elif current:
            runs.append("".join(current))
            current = []
    if current:
        runs.append("".join(current))
    if len(runs) < 2:
        return
    seen: set[str] = set()
    for run in runs:
        wide = not run.isascii()
        if len(run) >= (MIN_SUB_WIDE if wide else MIN_SUB) and run not in seen:
            seen.add(run)
            yield run


class NeedleBuilder:
    """Collect one plan's needles, dropping repeats, and seal them."""

    def __init__(self, plan_ref: str, scope: str, read_seq: int,
                 salt: str | None = None) -> None:
        self.plan_ref = plan_ref
        self.scope = scope
        self.read_seq = read_seq
        self.salt = salt or secrets.token_hex(_SALT_BYTES)
        self._needles: dict[str, Needle] = {}

    def _id(self, kind: str, text: str) -> str:
        digest = hmac.new(bytes.fromhex(self.salt), f"{kind}\n{text}".encode(), hashlib.sha256)
        return f"{kind}-{digest.hexdigest()[:20]}"

    def add(self, text: str, kind: NeedleKind, source_ref: str) -> Needle | None:
        """Add one needle (and its sub-needles for a name or secret); None when empty."""
        kind = NeedleKind(kind)
        cleaned = text.replace(BARRIER, "")
        if not fold(cleaned).strip(" "):
            return None
        needle_id = self._id(kind, cleaned)
        known = self._needles.get(needle_id)
        if known is not None:
            return known
        needle = Needle(id=needle_id, needle_class=needle_class(cleaned, kind), kind=kind,
                        source_ref=source_ref, text=cleaned,
                        value_type=value_type(cleaned, kind))
        self._needles[needle_id] = needle
        if kind in _SUB_KINDS:
            for part in sub_texts(cleaned):
                sub_id = self._id(NeedleKind.SUB, part)
                self._needles.setdefault(sub_id, Needle(
                    id=sub_id, needle_class=NeedleClass.G, kind=NeedleKind.SUB,
                    source_ref=source_ref,
                    text=part, parent_id=needle_id))
        return needle

    def widen(self, specs: Iterable[NeedleSpec]) -> None:
        """Add a rule's needles; the class still follows from the bytes."""
        for spec in specs:
            self.add(spec.text, spec.kind, spec.source_ref)

    @property
    def needles(self) -> list[Needle]:
        """The needles so far, in insertion order."""
        return list(self._needles.values())

    def sealed(self, bind_content: BindContent) -> NeedleSetV1:
        """The needle set as stored."""
        aead = _key(bind_content)
        sealed: list[SealedNeedleV1] = []
        for needle in self._needles.values():
            nonce = secrets.token_bytes(_NONCE_BYTES)
            ciphertext = aead.encrypt(nonce, needle.text.encode(_UTF8),
                                      _aad(self.plan_ref, needle.id))
            sealed.append(SealedNeedleV1(
                id=needle.id, needle_class=needle.needle_class, kind=needle.kind,
                value_type=needle.value_type, source_ref=needle.source_ref,
                parent_id=needle.parent_id, nonce=nonce.hex(), ciphertext=ciphertext.hex()))
        return NeedleSetV1(plan_ref=self.plan_ref, scope=self.scope, read_seq=self.read_seq,
                           salt=self.salt, needles=sealed)


def open_needles(record: NeedleSetV1, bind_content: BindContent) -> list[Needle]:
    """The needles of a stored set.

    Raises:
        cryptography.exceptions.InvalidTag: when a needle was edited, moved or sealed under
            another key.
    """
    aead = _key(bind_content)
    opened: list[Needle] = []
    for item in record.needles:
        text = aead.decrypt(bytes.fromhex(item.nonce), bytes.fromhex(item.ciphertext),
                            _aad(record.plan_ref, item.id)).decode(_UTF8)
        opened.append(Needle(id=item.id, needle_class=item.needle_class, kind=item.kind,
                             source_ref=item.source_ref, text=text,
                             value_type=item.value_type, parent_id=item.parent_id))
    return opened


def by_id(needles: Sequence[Needle]) -> dict[str, Needle]:
    """The needles keyed by id."""
    return {needle.id: needle for needle in needles}


SpanRef = tuple[str, int, int]
"""An Evidence part id and a byte range in message coordinates."""


def _part_bytes(store: KernelStore, span: SpanRef) -> str:
    """The readable text of one span of a part; withheld bytes are barriers."""
    (row,) = store.get_rows(RowKind.EVIDENCE, [span[0]]) or [None]
    if row is None or not row.get("text"):
        return ""
    ranges = [(int(item["byte_start"]), int(item["byte_end"]))
              for item in cast("list[Mapping[str, Any]]", row.get("withheld_spans") or [])]
    part_start = int(row["byte_start"])
    text = withheld_text(str(row["text"]), part_start, ranges).encode(_UTF8)
    return text[span[1] - part_start:span[2] - part_start].decode(_UTF8, errors="ignore")


def _add_values(builder: NeedleBuilder, text: str, source_ref: str) -> None:
    for kind, value in text_values(text):
        builder.add(value, kind, source_ref)


def collect(builder: NeedleBuilder, store: KernelStore, *, memory_ids: Iterable[str] = (),
            spans: Iterable[SpanRef] = (), name_row_ids: Iterable[str] = (),
            secrets_text: Iterable[tuple[str, str]] = ()) -> NeedleBuilder:
    """Read a plan's needles from the store at its read point.

    ``memory_ids``: the taken memories (their current statement and every quote span);
    ``spans``: the withheld spans; ``name_row_ids``: the name rows of the taken entities;
    ``secrets_text``: ``(registry ref, value)`` of registered secret values.
    """
    taken = sorted(set(memory_ids))
    items = [row for row in store.get_rows(RowKind.ITEM, taken) if row is not None]
    heads = store.get_rows(RowKind.REVISION, [str(row["current_revision_id"]) for row in items])
    for head in heads:
        if head is None:
            continue
        snapshot = cast("Mapping[str, Any]", head.get("snapshot") or {})
        statement = str(snapshot.get("statement", ""))
        if statement:
            builder.add(statement, NeedleKind.STATEMENT, str(head["object_id"]))
            _add_values(builder, statement, str(head["object_id"]))
        for quote in cast("list[Mapping[str, Any]]", snapshot.get("quote_spans") or []):
            ref = (str(quote["evidence_id"]), int(quote["byte_start"]), int(quote["byte_end"]))
            for piece in _part_bytes(store, ref).split(BARRIER):
                builder.add(piece, NeedleKind.SPAN, ref[0])
                _add_values(builder, piece, ref[0])
    for ref in spans:
        for piece in _part_bytes(store, ref).split(BARRIER):
            builder.add(piece, NeedleKind.SPAN, ref[0])
            _add_values(builder, piece, ref[0])
    for row in store.get_rows(RowKind.ENTITY_NAME, sorted(set(name_row_ids))):
        if row is not None:
            builder.add(str(row["name"]), NeedleKind.NAME, str(row["object_id"]))
    for ref, value in secrets_text:
        builder.add(value, NeedleKind.SECRET, ref)
    return builder
