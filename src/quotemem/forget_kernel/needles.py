"""A plan's needles: the exact bytes it takes, classed, sealed and opened.

A needle's class follows from its bytes and its source, never from its meaning:
- ``S``: a secret value; a withheld or quoted span of at least 24 characters; a span or value
  of at least 8 folded characters holding ``@`` or at least 4 digits, a whole mixed code
  with 4 digits, or a value of at least 5 digits
  (a code, a plate, a number written another way); a number of at least 4 digits that the
  request writes and a taken text holds, whole or as part of a longer number
  (`NeedleBuilder.ask`), a grounded three-digit value explicitly requested
  (`NeedleBuilder.add_short_code`), and a name the request names alone (`collect`).
- ``G``: everything else, including every statement and every other name.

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
from dataclasses import replace
from itertools import groupby, pairwise
from typing import Any, Final, cast

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.core.forget_reword import year_at
from quotemem.core.sensitivity_rules import CREDENTIALS
from quotemem.forget.targets import TargetSource, resolve_targets, short_value_spans
from quotemem.forget.written_amount import written_amount, written_amount_spans
from quotemem.forget_kernel.api import (
    Needle,
    NeedleClass,
    NeedleKind,
    NeedleSetV1,
    NeedleSpec,
    SealedNeedleV1,
    ValueType,
)
from quotemem.forget_kernel.surfaces import (
    KernelStore,
    ReadableEvidenceState,
    RowKind,
    withheld_text,
)
from quotemem.forget_kernel.views import (
    BARRIER,
    DIGIT_JOINERS,
    digit_value,
    fold,
    fold_mapped,
    is_cased_letter,
    is_letter_number,
    numeric_cover,
    numeric_written,
)

BindContent = Callable[[str, object], object]
"""The Writer's tenant-keyed digest (``Writer.bind_content``)."""

KEY_PURPOSE: Final = "forget-needles-key"
HKDF_INFO: Final = b"quotemem forget needles v1"
MIN_S_SPAN: Final = 24
MIN_S_VALUE: Final = 8
MIN_S_DIGITS: Final = 4
MIN_S_RUN: Final = 5
"""Digits that make a value strict at any length: a year or a time of day has 4."""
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


def _digits(text: str) -> int:
    return sum(digit_value(char) is not None for char in text)


def identifier(text: str) -> bool:
    """Whether a value reads as a long identifier: at least `MIN_S_VALUE` folded characters
    holding an ``@`` or at least `MIN_S_DIGITS` digits. Only these are armed against being said
    again; a shorter strict value is judged, never armed."""
    folded = fold(text).strip(" ")
    return len(folded) >= MIN_S_VALUE and (_AT in folded or _digits(folded) >= MIN_S_DIGITS)


def _valued(folded: str) -> bool:
    """A value that reads as an identifier: an address, or a number of at least
    `MIN_S_DIGITS` digits (a code, a phone, an account), or any text of at least `MIN_S_RUN`
    digits (``120719``, a plate). A few digits in words ("3-year-old", ``KX19 BHT``) or a
    year are shared by other facts too, so such a value is general."""
    from quotemem.core.forget_reword import is_code

    digits = _digits(folded)
    if digits == MIN_S_DIGITS and any(map(str.isalpha, folded)):
        return folded.isalnum() or len(folded) >= MIN_S_VALUE or is_code(folded)
    return digits >= MIN_S_RUN or len(folded) >= MIN_S_VALUE and (
        _AT in folded or digits >= MIN_S_DIGITS)


def _iban_end(text: str, start: int) -> int | None:
    """End of a grouped bank account with a valid IBAN checksum."""
    head = text[start:start + 4]
    if not (head.isascii() and all(map(is_cased_letter, head[:2])) and head[2:].isdecimal()
            and text[start + 4:start + 5] == " "):
        return None
    body = ""
    for end in range(start + 5, min(len(text), start + 42)):
        char = text[end]
        if char == " " and len(body) % 4 == 0:
            continue
        if not char.isascii() or not is_letter_number(char):
            break
        body += char
        if 11 <= len(body) <= 30 and (end + 1 == len(text) or not is_letter_number(text[end + 1])):
            digits = "".join(str(int(c, 36)) for c in body + head)
            if int(digits) % 97 == 1:
                return end + 1
    return None


def identifier_spans(text: str) -> Iterator[tuple[str, int, int]]:
    """Comparable identifiers and their raw character bounds, never a short number alone."""
    from quotemem.agent.secrets import candidate_tokens, normalize_value
    from quotemem.core.forget_reword import code_ranges

    view = fold_mapped(text)
    folded = view.text
    addresses: list[tuple[int, int]] = []
    if _AT in folded:
        for low, high in candidate_tokens(folded):
            token = normalize_value(folded[low:high])
            if _AT in token and identifier(token):
                start = folded.index(token, low, high)
                addresses.append((start, start + len(token)))
                yield token, *view.raw_span(start, start + len(token))
    stop = 0
    for start, end in code_ranges(folded):
        if start < stop or any(low <= start < high for low, high in addresses):
            continue
        end = _iban_end(folded, start) or end
        stop = end
        code = folded[start:end].replace(" ", "").replace("-", "").lstrip("+")
        digits = _digits(code)
        if digits >= MIN_S_VALUE or (digits >= MIN_S_DIGITS and any(map(is_cased_letter, code))):
            yield code, *view.raw_span(start, end)


def copied_identifiers(text: str) -> Iterator[str]:
    """Whole identifiers only. A fragment of a credential belongs to the secret sweep."""
    from quotemem.agent.secrets import secret_spans

    secrets = secret_spans(text)
    for key, low, high in identifier_spans(text):
        if not any(start <= low and high <= end and (low, high) != (start, end)
                   for _, start, end in secrets):
            yield key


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


def text_values(
    text: str, *, numeric_text: str | None = None,
) -> Iterator[tuple[NeedleKind, str]]:
    """The specific values a taken text holds: every secret the service's detectors recognize
    (``SECRET``), every token or number that reads as an identifier (``VALUE``: an address,
    at least `MIN_S_DIGITS` digits in `MIN_S_VALUE` characters, or `MIN_S_RUN` digits), and
    every amount of `MIN_S_RUN` digits or whole date the numeric view reads (``VALUE``). A
    word without digits or an ``@`` is never a value, so no name is. Currency amounts
    have their own typed needles. ``numeric_text`` carries the same text with currency
    forms masked using the containing Evidence part's bounds."""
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
    text = _without_amounts(text) if numeric_text is None else numeric_text
    tokens = [normalize_value(text[low:high]) for low, high in candidate_tokens(text)]
    runs = list(_number_runs(text))
    found = [value for value in dict.fromkeys((*tokens, *runs))
             if value not in seen and _valued(fold(value).strip(" "))]
    for value in found:
        # A token inside a longer number is that number ("4960913" of "0114 4960913").
        if not any(value != run and value in run for run in runs if run in found):
            seen.add(value)
            yield NeedleKind.VALUE, value
    # An amount or a whole date as the numeric view reads it ("450,000", "4 March 2016"), in
    # its written form, so every other form of it is found by its canonical value; never a
    # form inside a value already found.
    for value, form in numeric_written(text):
        if (value.count(_DASH) == 2 or (_DASH not in value and len(value) >= MIN_S_RUN)) and (
                not any(form in known for known in seen)):
            seen.add(form)
            yield NeedleKind.VALUE, form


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
        self.kept: tuple[str, ...] = ()
        """The memories the prepare's judge kept (`surfaces.Row.kept`)."""
        self.referents: tuple[str, ...] = ()
        """The forget's referent entities."""

    def _id(self, kind: str, text: str) -> str:
        digest = hmac.new(bytes.fromhex(self.salt), f"{kind}\n{text}".encode(), hashlib.sha256)
        return f"{kind}-{digest.hexdigest()[:20]}"

    def add(self, text: str, kind: NeedleKind, source_ref: str, *,
            strict: bool = False) -> Needle | None:
        """Add one needle (and its sub-needles for a name or secret); None when empty.
        ``strict`` makes it ``S`` whatever its bytes (a value the request writes)."""
        kind = NeedleKind(kind)
        cleaned = text.replace(BARRIER, "")
        if not fold(cleaned).strip(" "):
            return None
        needle_id = self._id(kind, cleaned)
        known = self._needles.get(needle_id)
        if known is not None:
            if strict and known.needle_class is not NeedleClass.S:
                known = self._needles[needle_id] = replace(known, needle_class=NeedleClass.S)
            return known
        needle = Needle(id=needle_id, needle_class=NeedleClass.S if strict
                        else needle_class(cleaned, kind), kind=kind,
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

    def add_short_code(self, digits: str, source_ref: str) -> Needle | None:
        """Add a strict value from an explicitly requested, grounded short code.

        Args:
            digits: The resolver's canonical spelling of exactly three ASCII digits.
            source_ref: The reference of the selected source occurrence.

        Returns:
            The strict needle to seal and check at confirm, or None for noncanonical input.
        """
        if len(digits) != 3 or not digits.isascii() or not digits.isdecimal():
            return None
        needle_id = self._id(ValueType.SHORT_CODE, digits)
        return self._needles.setdefault(needle_id, Needle(
            id=needle_id, needle_class=NeedleClass.S, kind=NeedleKind.VALUE,
            source_ref=source_ref, text=digits, value_type=ValueType.SHORT_CODE))

    def add_currency_amount(self, form: str, source_ref: str) -> None:
        """Seal a complete, currency-anchored amount taken from Evidence."""
        if written_amount(form, canonical_grouping=True) is None:
            return
        needle_id = self._id(ValueType.CURRENCY_AMOUNT, form)
        self._needles.setdefault(needle_id, Needle(
            id=needle_id, needle_class=(
                NeedleClass.S if _digits(form) >= MIN_S_DIGITS else NeedleClass.G),
            kind=NeedleKind.VALUE, source_ref=source_ref, text=form,
            value_type=ValueType.CURRENCY_AMOUNT))

    def ask(self, requests: Iterable[str]) -> None:
        """Make strict each number of at least `MIN_S_DIGITS` digits a request writes that a
        needle holds, whole or as part of a longer number, in any written form (``1745`` of
        "forget the door code 1745" and a taken "door code 17-45"; ``6819`` of "the card ending
        in 6819" and a taken "5310 2287 4416 6819"): the user named a value of what is
        forgotten, or the part of it they know it by, so a reading of it left anywhere keeps
        the forget from being complete."""
        taken = {digits for needle in self._needles.values()
                 for run in _number_runs(_without_amounts(needle.text))
                 if len(digits := _digit_text(run)) >= MIN_S_DIGITS}
        for request in requests:
            for run in _number_runs(_without_amounts(request)):
                digits = _digit_text(run)
                if len(digits) >= MIN_S_DIGITS and any(digits in whole for whole in taken):
                    self.add(run, NeedleKind.VALUE, self.plan_ref, strict=True)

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
                           salt=self.salt, needles=sealed, kept=sorted(self.kept),
                           referents=sorted(self.referents))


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


def _digit_text(text: str) -> str:
    return "".join(str(value) for char in text if (value := digit_value(char)) is not None)


def by_id(needles: Sequence[Needle]) -> dict[str, Needle]:
    """The needles keyed by id."""
    return {needle.id: needle for needle in needles}


SpanRef = tuple[str, int, int]
"""An Evidence part id and a byte range in message coordinates."""


def _taken_part(builder: NeedleBuilder, store: KernelStore, span: SpanRef) -> set[str]:
    """Collect a span's values with currency bounds established in the full Evidence part."""
    source_ref, start, end = span
    (row,) = store.get_rows(RowKind.EVIDENCE, [source_ref]) or [None]
    if (row is None or row.get("scope_id") != builder.scope or not row.get("text")
            or row.get("state") != ReadableEvidenceState.ACTIVE):
        return set()
    part_start = int(row["byte_start"])
    text = _readable_part(row)
    part = slice(start - part_start, end - part_start)
    raw = text.encode(_UTF8)
    if not part_start <= start < end <= part_start + len(raw):
        return set()
    try:
        raw[part].decode(_UTF8)
    except UnicodeDecodeError:
        return set()
    masked = bytearray(raw)
    clipped = False
    byte_end = previous_char_end = 0
    for low, high in written_amount_spans(text):
        byte_start = byte_end + len(text[previous_char_end:low].encode(_UTF8))
        byte_end = byte_start + len(text[low:high].encode(_UTF8))
        previous_char_end = high
        money_start, money_end = part_start + byte_start, part_start + byte_end
        if start <= money_start and money_end <= end:
            builder.add_currency_amount(text[low:high], f"{source_ref}:{money_start}:{money_end}")
        elif money_start < end and start < money_end:
            clipped = True
        masked[byte_start:byte_end] = b"\x00" * (byte_end - byte_start)

    numeric_text = masked[part]
    cited: set[str] = set()
    offset = 0
    for piece in raw[part].split(b"\x00"):
        next_offset = offset + len(piece)
        text = piece.decode(_UTF8, errors="ignore")
        outside_amounts = numeric_text[offset:next_offset].decode(_UTF8, errors="ignore")
        if not clipped and (text == outside_amounts or any(map(is_letter_number, outside_amounts))):
            builder.add(text, NeedleKind.SPAN, source_ref)
        cited.update(_add_values(builder, text, source_ref, numeric_text=outside_amounts))
        offset = next_offset + 1
    return cited


def _readable_part(row: Mapping[str, Any]) -> str:
    ranges = [(int(item["byte_start"]), int(item["byte_end"]))
              for item in cast("list[Mapping[str, Any]]", row.get("withheld_spans") or [])]
    return withheld_text(str(row["text"]), int(row["byte_start"]), ranges)


def short_values(snapshot: Mapping[str, Any], *, by_statement: bool = False,
                 cited: Iterable[str] = ()) -> list[str]:
    """Exclude mixed components using recorded or independently checked boundaries."""
    statement = _without_amounts(str(snapshot.get("statement", "")))
    time_expr: object = snapshot.get("time_expr")
    told = str(cast("Mapping[str, Any]", time_expr).get("text") or "") if isinstance(
        time_expr, Mapping) else ""
    times = {_digit_text(run) for run in _number_runs(told)}
    identifiers = _mixed_spans(snapshot, statement, set(cited))
    explicit = set(cast("Sequence[str]", snapshot.get("keywords") or ()))
    # Cut at the recorded boundaries before joining any digit groups.
    # The same digits beside a cited value can be a separate occurrence.
    edges = {0, len(statement)}
    for low, high in identifiers:
        edges.update((low, high))
    runs: list[str] = []
    for start, end in pairwise(sorted(edges)):
        inside = any(low <= start and end <= high for low, high in identifiers)
        at = start
        for run in _number_runs(statement[start:end]):
            offset = statement.index(run, at)
            at = offset + len(run)
            digits = _digit_text(run)
            if (len(digits) == MIN_S_DIGITS and (not inside or run in explicit)
                    and digits not in times
                    and not (by_statement and year_at(statement, offset, at))):
                runs.append(run)
    return runs


def _recorded_codes(snapshot: Mapping[str, Any], statement: str) -> Iterator[tuple[int, int]]:
    """Locate stored mixed values independently of the surrounding writing system."""
    keys = set(cast("Sequence[str]", snapshot.get("keywords") or ()))
    for key in sorted(keys):
        if not (key.isalnum() and any(map(str.isalpha, key)) and _digits(key) == MIN_S_DIGITS):
            continue
        start = statement.find(key)
        while start >= 0:
            end = start + len(key)
            yield start, end
            start = statement.find(key, end)


def _mixed_spans(snapshot: Mapping[str, Any], statement: str,
                 cited: set[str]) -> list[tuple[int, int]]:
    """A mixed identifier is recorded directly or checked in both statement and quote."""
    spans = list(_recorded_codes(snapshot, statement))
    if "keywords" in snapshot and not cited:
        return spans
    if not any(map(str.isdecimal, statement)):
        return spans
    # A sealed statement has no field index. Only a distinct token that
    # the same sweep checks in full can vouch for the digits it contains.
    from quotemem.agent.secrets import normalize_value

    words = statement.split()
    checked = {value for _, value in text_values(statement) if any(map(str.isalpha, value))}
    if "keywords" in snapshot:
        checked.intersection_update(cited)
    at = 0
    for word in words:
        start = statement.index(word, at)
        at = start + len(word)
        value = normalize_value(word)
        if (value in checked and value in word
                and any(map(str.isalnum, statement[:start] + statement[at:]))):
            low = start + word.index(value)
            for joined, chars in groupby(value, str.isalnum):
                part = "".join(chars)
                if joined and _digits(part) == MIN_S_DIGITS and any(map(str.isalpha, part)):
                    spans.append((low, low + len(part)))
                low += len(part)
    return spans


def _without_amounts(text: str) -> str:
    pieces: list[str] = []
    end = 0
    for low, high in written_amount_spans(text):
        pieces.extend((text[end:low], BARRIER))
        end = high
    return "".join((*pieces, text[end:]))


def _add_values(builder: NeedleBuilder, text: str, source_ref: str, *,
                numeric_text: str | None = None) -> set[str]:
    values: set[str] = set()
    for kind, value in text_values(text, numeric_text=numeric_text):
        builder.add(value, kind, source_ref)
        values.add(value)
    return values


def _add_short_codes(builder: NeedleBuilder, store: KernelStore, requests: Sequence[str],
                     spans: Iterable[SpanRef]) -> None:
    """Add the resolver's short values from within the prepared plan's Evidence."""
    ranges: dict[str, set[tuple[int, int]]] = {}
    for evidence_id, start, end in spans:
        ranges.setdefault(evidence_id, set()).add((start, end))
    if not ranges:
        return

    def sources() -> Iterator[TargetSource]:
        for row in store.get_rows(RowKind.EVIDENCE, sorted(ranges)):
            if (row is not None and row.get("state") == ReadableEvidenceState.ACTIVE
                    and row.get("text")):
                yield TargetSource(str(row["object_id"]), int(row["byte_start"]),
                                   _readable_part(row))

    for value in resolve_targets(requests, sources()):
        if any(start <= value.byte_start and value.byte_end <= end
               for start, end in ranges[value.source_ref]):
            source = f"{value.source_ref}:{value.byte_start}:{value.byte_end}"
            builder.add_short_code(value.digits, source)


def collect(builder: NeedleBuilder, store: KernelStore, *, memory_ids: Iterable[str] = (),
            revisions: Mapping[str, str | None] | None = None,
            originals: Mapping[str, Sequence[SpanRef]] | None = None,
            spans: Iterable[SpanRef] = (), name_row_ids: Iterable[str] = (),
            secrets_text: Iterable[tuple[str, str]] = (),
            requests: Sequence[str] = (), asked_names: Iterable[str] = (),
            value_requests: Sequence[str] = ()) -> NeedleBuilder:
    """Read a plan's needles from the store at its read point.

    ``memory_ids``: the taken memories and ``revisions`` their expected heads. A quote can
    support several assertions. Use its approved ``originals`` only at the selected head.
    ``spans``: the withheld spans; ``name_row_ids``: the name rows of the taken entities;
    ``secrets_text``: ``(registry ref, value)`` of registered secret values; ``requests``:
    the user's request texts, whose numbers a taken text holds are strict (`NeedleBuilder.ask`);
    ``asked_names``: the names the requests name alone, each a strict name needle. A needle
    the request writes has the plan as its source. ``value_requests`` contains the settled
    asked text for short values grounded in taken Evidence.
    """
    taken = sorted(set(memory_ids))
    items = [row for row in store.get_rows(RowKind.ITEM, taken)
             if row is not None and row.get("scope_id") == builder.scope and (
                 revisions is None or
                 revisions.get(row["object_id"]) == row["current_revision_id"])]
    heads = store.get_rows(RowKind.REVISION, [str(row["current_revision_id"]) for row in items])
    unique = dict.fromkeys(spans)
    if originals is not None:
        for row in items:
            unique.update(dict.fromkeys(originals.get(row["object_id"], ())))
    value_spans = list(unique)
    values = {ref: _taken_part(builder, store, ref) for ref in value_spans}
    for head in heads:
        if head is None:
            continue
        snapshot = cast("Mapping[str, Any]", head.get("snapshot") or {})
        statement = str(snapshot.get("statement", ""))
        if statement:
            builder.add(statement, NeedleKind.STATEMENT, str(head["object_id"]))
            _add_values(builder, statement, str(head["object_id"]))
            for low, high in _recorded_codes(snapshot, statement):
                builder.add(statement[low:high], NeedleKind.VALUE, str(head["object_id"]),
                            strict=True)
            # A by-id forget can bind a credential without the digits
            # appearing in the request. Check the same whole occurrences
            # that an explicit short-value request would check.
            if CREDENTIALS in (snapshot.get("sensitivity_classes") or ()):
                for digits, _, _ in short_value_spans(_without_amounts(statement)):
                    builder.add_short_code(digits, str(head["object_id"]))
        cited: set[str] = set()
        for quote in cast("list[Mapping[str, Any]]", snapshot.get("quote_spans") or []):
            # A standalone audit by ID checks that revision's own citations.
            # A live plan supplies its approved intervals, even if empty.
            if originals is None and revisions is None:
                span = str(quote["evidence_id"]), int(quote["byte_start"]), int(quote["byte_end"])
                if span not in values:
                    values[span] = _taken_part(builder, store, span)
                    value_spans.append(span)
            for (source, start, end), found in values.items():
                if source == quote["evidence_id"] and (
                        quote["byte_start"] <= start and end <= quote["byte_end"]):
                    cited.update(found)
        if statement:
            for value in short_values(snapshot, by_statement=bool(requests), cited=cited):
                builder.add(value, NeedleKind.VALUE, str(head["object_id"]), strict=True)
    for row in store.get_rows(RowKind.ENTITY_NAME, sorted(set(name_row_ids))):
        if row is not None:
            builder.add(str(row["name"]), NeedleKind.NAME, str(row["object_id"]))
    for ref, value in secrets_text:
        builder.add(value, NeedleKind.SECRET, ref)
    for name in asked_names:
        builder.add(name, NeedleKind.NAME, builder.plan_ref, strict=True)
    builder.ask(requests)
    if value_requests:
        _add_short_codes(builder, store, value_requests, value_spans)
    for request in requests:
        builder.add(request, NeedleKind.REQUEST, builder.plan_ref)
    return builder
