"""The source journal: a JSON Lines record of an agent store.

Within a release, ``quotemem export`` and ``quotemem rebuild`` use the journal
to rebuild a store from its own verbatim evidence. A rebuild replays a journal of
its own release only (`require_release`). It holds what the user
said, in the order the store received it, and what the user asked to forget, and
the coordinates of quoted words (``retired``, ``held``) and their digests. When every
support group lost a quote, ``source_removed`` identifies the memory by id in the plan.

Format ``quotemem-source-journal``, version 2, or version 3 when it holds a
``forgotten_value`` range (`journal_version`); a reader reads versions 1, 2 and 3 (version 1
has no ``retired`` ranges, and neither 1 nor 2 has a ``forgotten_value`` range). UTF-8, one
JSON object per line, keys sorted. Lines in order:

1. ``header``: ``format``, ``version``, ``exported_at_ms``, ``aml_version`` (the
   QuoteMem release that wrote it, `running_release`), ``store`` (``embedding_model``,
   ``embedding_dimensions``, ``add_mode`` of the exported store; informational, a
   rebuild may choose others) and ``encryption`` (``scheme`` ``aes-256-gcm``, the sealing
   key's ``key_id`` fingerprint and, for a passphrase key, its ``kdf``: scrypt salt and
   cost; ``quotemem.agent.journal_key``).
2. ``add`` records, in the order the store committed them. Each is one Add
   request as stored: ``user_id``, ``session_id``, ``request_id``,
   ``ingested_at_ms`` and ``messages`` (``role``, ``content``, and when present
   ``timestamp`` in Unix milliseconds, ``utc_offset_minutes`` (the sender's UTC
   offset), ``speaker``, ``source_participant``, ``attributed`` and ``undated_import``), and
   ``privacy_data``, ``keep`` or ``off``: the position of the privacy switch its words were
   written under (``agent.privacy.Rules.written``), which the rebuilt store keeps with the Add.
   A surviving sample record identifies the bundled fact by edition, local id and digest.
   A withdrawn sample's remaining words are for reading only.
   When a title contains a hidden value, the public IDs and retirement links
   use the withheld marker. The journal key seals their originals in ``sealed_ids``
   for replay, bound to the public record.
   Bytes a forget withheld are not in ``content``: each withheld range, and each
   part a privacy erasure emptied, is replaced by the read path's withheld marker
   (``quotemem.core.readability.WITHHELD_MARKER``). ``withheld``
   lists the withheld ranges by coordinates only (``ordinal``, the message's
   position in ``messages``, and ``byte_start``/``byte_end`` in the
   original message's UTF-8 bytes, with the ``reason``), and ``erased_parts``
   counts the erased parts. A ``forgotten_message`` range is a part of a message the person
   deleted on its own: a rebuild withholds that message whole again. A
   ``forgotten_conversation`` range says that the person forgot the conversation: a rebuild
   withholds every message of the Add. Journals of earlier releases, which have no
   ``forgotten_message`` range, may count in ``ordinal`` messages they left out of
   ``messages``. A ``forgotten_value`` range is a kept value that a
   forget marked, said in the Add before that forget (``quotemem.core.forgotten_values``);
   a rebuild withholds it again right after replaying the Add, as it does a
   ``restated_forgotten`` range. An earlier release would replay it as an ordinary
   range, so it refuses a version 3 journal.
   ``retired`` lists the quoted words of each memory the
   store held ended (superseded, corrected or retracted) whose successor no longer
   exists, because the user asked to forget it or its source was erased: the
   ``message`` (its position in ``messages``), ``byte_start``/``byte_end`` in that
   message's ``content`` as written here, how it ``ended`` (``update``,
   ``correct`` or ``retract``), and ``after``: the ``session_id`` and
   ``request_id`` of the last Add of the same user the store had taken in before
   the memory ended (this Add itself or a later one). The successor's words are
   withheld, so a replay alone would make such a memory current again; a rebuild
   ends the memories that quote these words right after replaying that Add, so the
   later Adds meet it ended as the store did (``quotemem.api.memory_retire``). Words a
   memory the store still holds current also quotes are not named: they cannot
   tell the two apart. Coordinates only: the words are the message's own, already
   in ``content``.
   ``held`` (absent when empty) lists, for a user who has a forget, the quoted words of
   each memory the store held when exported: the ``message``, ``byte_start``/``byte_end``
   as for ``retired``, and ``statement``, the SHA-256 of the memory's statement
   (`held_digest`), never its words. A rebuild's safety pass never forgets again a
   memory the replay drew with the same statement from the same words: the store kept
   it through every forget (``quotemem.agent.rebuild``). A ``fragment`` is a visible part
   of a quote. It can identify only that same statement.
3. ``forget`` records, in the order the store carried them out: ``user_id``,
   ``at_ms``, ``statement_count`` and ``sealed``, the statements of the memories
   one forget operation retired, sealed with AES-256-GCM under the header's key
   (associated data: format, version, key id, user, time and count) as a JSON list
   of objects (`JournalStatementV1`): each ``statement`` and what its tombstone kept
   besides its words, ``vector`` and its ``space`` (the tombstone's vector) and
   ``values`` and their ``values_space`` (its value vectors, ``store.forget_values``),
   each vector the base64 of its little-endian 64-bit floats. A memory's words have
   ``stated``, a name has its ``bearer``, and a deletion of a message has ``with_message``.
   A rebuild opens the statements and forgets
   them again at their place in time among the Adds (before the first Add ingested
   after ``at_ms``), so a restatement the user made after a forget meets that forget
   as it did in the store: each statement is tombstoned over the withheld markers
   (``AgentStore.forget_withheld``) and forgotten again over the Evidence of the Adds
   before it (``AgentStore.forget_earlier``), and after every Add a safety pass does
   both once more: a current memory the replay drew again from what was said before a
   forget is forgotten again, without a vote when its words or the forget shadow
   match it, else when the judge finds it states the fact, unless the store held it
   (``held``). The statement and its values are never sent to a provider again: a
   rebuild in the same embedding space reads them by these vectors, one in another
   by words alone (``quotemem.agent.rebuild``). They are the only forgotten content
   the journal holds, and never appear in clear; the file is still written with
   mode 0600, since the Adds are the user's own words.
4. ``end``: the record counts and ``sha256``, the SHA-256 of every byte before
   the ``end`` line. A journal without a matching ``end`` is incomplete.

A reader rejects an unknown ``format``, a newer ``version`` and an unknown record
type, so a journal is never half understood.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, cast

from pydantic import ConfigDict, Field, PrivateAttr, ValidationError

from quotemem.agent.journal_key import JournalEncryptionV1, JournalKey, JournalSealedV1
from quotemem.core.entities import EndedV1, SourceRole
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_forms import FormIndexV1
from quotemem.core.identity import ULID, integrity_digest
from quotemem.core.platform_files import open_private_file
from quotemem.core.readability import WITHHELD_MARKER as WITHHELD_MARKER
from quotemem.core.run_inputs import PrivacyPosition
from quotemem.core.source_participants import SourceMetadataVersion
from quotemem.store.add_review import HeldReview
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.finished import SampleMemory

JOURNAL_FORMAT: Final = "quotemem-source-journal"
JOURNAL_VERSION: Final = 3
"""The newest version; a journal holding no ``forgotten_value`` range is written as
`PLAIN_VERSION`, which earlier releases read (`journal_version`)."""
PLAIN_VERSION: Final = 2
READABLE_VERSIONS: Final = frozenset({1, 2, 3})
"""The versions a reader opens; version 1 has no ``retired`` ranges, and neither 1 nor 2
has a ``forgotten_value`` range."""
FORGOTTEN_VALUE: Final = "forgotten_value"
FORGOTTEN_CONVERSATION: Final = "forgotten_conversation"
"""The reason of a part of a conversation the person forgot whole."""
FORGOTTEN_MESSAGE: Final = "forgotten_message"
"""The reason of a part of a message the person deleted on its own."""


def running_release() -> str:
    """The QuoteMem release this process runs: what a journal header's ``aml_version`` records."""
    try:
        return version("quotemem")
    except PackageNotFoundError:
        return "unknown"


def require_release(header: JournalHeaderV1) -> None:
    """Only the writer knows how to replay its journal, including withheld ordinals.

    Raises:
        QuoteMemError: ``schema_invalid`` naming the release that wrote the journal.
    """
    if header.aml_version != running_release():
        keep = " with `--privacy-data keep` to retain privacy data" if header.kept_secrets else ""
        raise QuoteMemError(
            "schema_invalid",
            f"Use QuoteMem {header.aml_version} to rebuild this journal{keep}.")


class _Record(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class JournalStoreV1(_Record):
    """What the exported store was bound to; a rebuild may bind differently."""

    embedding_model: str | None = None
    embedding_dimensions: Literal[1024, 2048] | None = None
    add_mode: str | None = None
    demo: bool = Field(default=False, exclude_if=lambda value: not value)


class JournalHeaderV1(_Record):
    """The first line."""

    type: Literal["header"] = "header"
    format: Literal["quotemem-source-journal"] = JOURNAL_FORMAT
    version: Literal[1, 2, 3] = JOURNAL_VERSION
    exported_at_ms: int
    aml_version: str
    store: JournalStoreV1
    encryption: JournalEncryptionV1
    kept_secrets: Annotated[bool | None, Field(exclude_if=lambda value: value is None)] = None
    """True when the exported folder kept secrets (``QUOTEMEM_PRIVACY_DATA``): its Evidence
    may hold them as written. Absent otherwise."""


class JournalMessageV1(_Record):
    """One stored message, with withheld bytes replaced."""

    role: SourceRole
    content: Annotated[str, Field(min_length=1)]
    markers: list[Annotated[int, Field(ge=0)]] = Field(
        default_factory=list[int], exclude_if=lambda value: not value)
    """Zero-based occurrences inserted by export, excluding the person's own literal text."""
    timestamp: int | None = None
    after_write_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    undated_import: bool = Field(default=False, exclude_if=lambda value: not value)
    attributed: bool = Field(default=False, exclude_if=lambda value: not value)
    utc_offset_minutes: int | None = None
    speaker: str | None = None
    source_participant: dict[str, Any] | None = None
    sealed_reviews: list[JournalSealedV1] = Field(default_factory=list[JournalSealedV1],
                                                  exclude_if=lambda value: not value)
    _reviews: list[HeldReview] = PrivateAttr(default_factory=list[HeldReview])

    @property
    def reviews(self) -> list[HeldReview]:
        """Reviews opened in memory only. Never include them in a journal dump."""
        return self._reviews


class JournalWithheldV1(_Record):
    """One withheld range, by coordinates only."""

    ordinal: Annotated[int, Field(ge=0)]
    """The message's position in ``JournalAddV1.messages``."""
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(ge=0)]
    reason: str


class JournalAddRefV1(_Record):
    """One Add of the same user, by its session and request ids."""

    session_id: Annotated[str, Field(min_length=1)]
    request_id: Annotated[str, Field(min_length=1)]


class JournalRetiredV1(_Record):
    """Quoted words of a memory that ended without a surviving successor, and the
    Add of the same user after which it had ended."""

    message: Annotated[int, Field(ge=0)]
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(ge=1)]
    ended: Literal["update", "correct", "retract"]
    after: JournalAddRefV1
    end_at: EndedV1 | None = None
    """When an update ended it, as the store's row recorded it; None when it recorded none."""
    history_from: Annotated[int, Field(ge=2)] | None = None


class JournalHeldV1(_Record):
    """Quoted words of a memory the store held when exported, and its statement's digest."""

    message: Annotated[int, Field(ge=0)]
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(ge=1)]
    statement: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    history_from: Annotated[int, Field(ge=2)] | None = None
    """First visible version in the original history. Replay assigns fresh version numbers."""
    fragment: bool = Field(default=False, exclude_if=lambda value: not value)


class JournalRemovedV1(_Record):
    """A surviving head whose support groups each lost a quote."""

    memory_id: ULID
    end_at: EndedV1 | None = None
    history_from: Annotated[int, Field(ge=2)] | None = None


def held_digest(statement: str) -> str:
    """The ``statement`` of a ``held`` range: the SHA-256 of a memory's statement."""
    return hashlib.sha256(statement.encode("utf-8", errors="surrogatepass")).hexdigest()


class JournalPersonFactV1(_Record):
    """The original messages of one surviving head and its role in a decision."""

    messages: list[str]
    statement: str
    kept: bool
    moved: bool
    spelling: str | None = None
    length: int = 0


class JournalPersonV1(_Record):
    """A decision after this Add. All references are digests, with no local ids."""

    action: Literal["merge", "part"]
    facts: list[JournalPersonFactV1]


class _Identities(_Record):
    """The identifiers needed to resume an Add and link its retired quotes."""

    current: JournalAddRefV1
    after: list[JournalAddRefV1]


class JournalFinishedV1(_Record):
    """A finished sample fact still supported by its exact message."""

    edition: str
    local_id: ULID
    digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

    @classmethod
    def capture(cls, memory: SampleMemory) -> JournalFinishedV1:
        return cls(edition=memory.revision.snapshot.pipeline_version,
                   local_id=memory.item.object_id, digest=integrity_digest(memory))


class JournalAddV1(_Record):
    """One Add request as the store holds it."""

    type: Literal["add"] = "add"
    user_id: Annotated[str, Field(min_length=1)]
    session_id: Annotated[str, Field(min_length=1)]
    request_id: Annotated[str, Field(min_length=1)]
    sealed_ids: JournalSealedV1 | None = None
    """Both IDs and retirement links when a title is hidden. Open before replay."""
    _protect_ids: bool = PrivateAttr(default=False)
    ingested_at_ms: int
    source_metadata_version: SourceMetadataVersion | None = Field(
        default=None, exclude_if=lambda value: value is None)
    unattended: bool = Field(default=False, exclude_if=lambda value: not value)
    """A replay of this Add cannot answer a chat question."""
    privacy_data: PrivacyPosition | None = Field(
        default=None, exclude_if=lambda value: value is None)
    """The position of the privacy switch its words were written under
    (``agent.privacy.Rules.written``). A replay hands it on."""
    messages: Annotated[list[JournalMessageV1], Field(min_length=1)]
    withheld: list[JournalWithheldV1] = Field(default_factory=list[JournalWithheldV1])
    erased_parts: Annotated[int, Field(ge=0)] = 0
    retired: list[JournalRetiredV1] = Field(default_factory=list[JournalRetiredV1])
    held: list[JournalHeldV1] = Field(default_factory=list[JournalHeldV1],
                                      exclude_if=lambda value: not value)
    people: list[JournalPersonV1] = Field(default_factory=list[JournalPersonV1],
                                          exclude_if=lambda value: not value)
    source_removed: list[JournalRemovedV1] = Field(default_factory=list[JournalRemovedV1],
                                                   exclude_if=lambda value: not value)
    finished: JournalFinishedV1 | Literal["withdrawn"] | None = Field(
        default=None, exclude_if=lambda v: v is None)

    def came_from(self, memory: SampleMemory) -> bool:
        """Match a sample's original message, even when some words are gone."""
        from quotemem.core.identity import scope_id
        from quotemem.store.finished import SAMPLE_USER, bound_id

        source = memory.evidence
        scope = scope_id("user", SAMPLE_USER)
        return (self.user_id == SAMPLE_USER and len(self.messages) == 1
                and self.request_id == bound_id(scope, 0, source.request_id)
                and self.session_id == bound_id(scope, 0, source.session_id)
                and self.ingested_at_ms == source.ingested_at)

    def supports(self, memory: SampleMemory) -> bool:
        """Only an unmodified message can load a fact from the finished set."""
        if not self.came_from(memory) or self.erased_parts or self.source_removed:
            return False
        source = memory.evidence
        message, = self.messages
        return (message.role == source.role and message.timestamp == source.source_observed_at
                and message.content == memory.quote + (
                    WITHHELD_MARKER if source.withheld_spans else "")
                and message.markers == ([0] if source.withheld_spans else [])
                and self.withheld == [JournalWithheldV1(
                    ordinal=0, byte_start=cut.byte_start, byte_end=cut.byte_end,
                    reason=cut.reason) for cut in source.withheld_spans])

    def protect_ids(self) -> None:
        """Keep the actual request identity for replay only."""
        self._protect_ids = True

    def identities(self, key: JournalKey | None, *, seal: bool) -> JournalAddV1:
        """Bind the hidden IDs to the whole public Add, including its sealed reviews."""
        if seal and not self._protect_ids or not seal and self.sealed_ids is None:
            return self
        if key is None:
            raise QuoteMemError("input_required", "A hidden title needs the journal key")
        if seal:
            ids = _Identities(
                current=JournalAddRefV1(session_id=self.session_id, request_id=self.request_id),
                after=[span.after for span in self.retired])
            blank = JournalAddRefV1(session_id=WITHHELD_MARKER, request_id=WITHHELD_MARKER)
            public = self.model_copy(update={
                **blank.model_dump(),
                "retired": [span.model_copy(update={"after": blank}) for span in self.retired]})
            sealed = key.seal(ids.model_dump_json().encode(), b"titles:" + _line(public))
            return public.model_copy(update={"sealed_ids": sealed})
        assert self.sealed_ids is not None
        public = self.model_copy(update={"sealed_ids": None})
        ids = _Identities.model_validate_json(
            key.open(self.sealed_ids, b"titles:" + _line(public)))
        return public.model_copy(update={
            **ids.current.model_dump(),
            "retired": [span.model_copy(update={"after": after})
                        for span, after in zip(self.retired, ids.after, strict=True)]})


def _reviews(add: JournalAddV1, key: JournalKey | None, *, seal: bool) -> JournalAddV1:
    """Bind each review to this request, message and position in the encrypted journal."""
    if not seal:
        add = add.identities(key, seal=False)
    messages: list[JournalMessageV1] = []
    for i, message in enumerate(add.messages):
        if not (message.sealed_reviews or message.reviews):
            messages.append(message)
            continue
        if key is None:
            raise QuoteMemError("input_required", "A held message needs the journal key")
        prefix = json.dumps([add.user_id, add.session_id, add.request_id, i]).encode()
        copy = message.model_copy(deep=True)
        if seal:
            copy = copy.model_copy(update={"sealed_reviews": [
                key.seal(value.model_dump_json().encode(), prefix + str(j).encode())
                for j, value in enumerate(message.reviews)]})
            copy.reviews.clear()
        else:
            copy.reviews.extend(HeldReview.model_validate_json(
                key.open(value, prefix + str(j).encode()))
                for j, value in enumerate(message.sealed_reviews))
        messages.append(copy)
    result = add.model_copy(update={"messages": messages})
    return result.identities(key, seal=True) if seal else result


class JournalForgetV1(_Record):
    """One forget operation as written: the statements it retired, sealed."""

    type: Literal["forget"] = "forget"
    user_id: Annotated[str, Field(min_length=1)]
    at_ms: int
    statement_count: Annotated[int, Field(ge=1)]
    sealed: JournalSealedV1


class JournalStatementV1(_Record):
    """One forgotten statement as a sealed forget holds it: its words and, when its tombstone
    kept them, the tombstone's vector and value vectors, each the base64 of its
    little-endian 64-bit floats."""

    statement: Annotated[str, Field(min_length=1)]
    vector: str | None = None
    space: Annotated[str, Field(min_length=1)] | None = None
    values: list[str] = Field(default_factory=list[str], exclude_if=lambda value: not value)
    values_space: Annotated[str, Field(min_length=1)] | None = None
    forms: FormIndexV1 | None = None
    stated: bool = Field(default=False, exclude_if=lambda value: not value)
    with_message: bool = Field(default=False, exclude_if=lambda value: not value)
    bearer: ULID | None = None


@dataclass(frozen=True)
class ForgottenVectors:
    """What the store a statement was forgotten in kept of it besides its words: its
    tombstone's vector and that vector's embedding space, the vectors of its values
    (``store.forget_values``) with theirs, and whether the words are what a memory said and not
    those of a request (``stated``). A rebuild into the same space finds and checks
    the statement by them, so it never embeds the statement or its values
    (``quotemem.agent.rebuild``)."""

    vector: tuple[float, ...]
    space: str
    values: tuple[tuple[float, ...], ...] = ()
    values_space: str = ""
    forms: FormIndexV1 | None = None
    stated: bool = False
    with_message: bool = False
    bearer: str | None = None


@dataclass(frozen=True)
class Forget:
    """One forget operation in clear; it exists only in memory and is sealed on write.

    ``vectors`` holds, per statement, what its tombstone kept besides its words
    (`ForgottenVectors`), or None; empty when nothing is known of any (`carried`).
    """

    user_id: str
    at_ms: int
    statements: tuple[str, ...]
    vectors: tuple[ForgottenVectors | None, ...] = ()

    def __post_init__(self) -> None:
        if self.vectors and len(self.vectors) != len(self.statements):
            raise QuoteMemError("schema_invalid", "A forget's vectors differ from its statements")

    def carried(self) -> tuple[ForgottenVectors | None, ...]:
        """Each statement's `ForgottenVectors`, None for one its forget kept none of."""
        return self.vectors or (None,) * len(self.statements)


class JournalCountsV1(_Record):
    """Record and content counts of one journal."""

    adds: Annotated[int, Field(ge=0)] = 0
    forgets: Annotated[int, Field(ge=0)] = 0
    messages: Annotated[int, Field(ge=0)] = 0
    content_bytes: Annotated[int, Field(ge=0)] = 0
    withheld_spans: Annotated[int, Field(ge=0)] = 0
    erased_parts: Annotated[int, Field(ge=0)] = 0
    forget_statements: Annotated[int, Field(ge=0)] = 0
    retired_ranges: Annotated[int, Field(ge=0)] = 0


class JournalEndV1(_Record):
    """The last line: counts and the digest of every line before it."""

    type: Literal["end"] = "end"
    counts: JournalCountsV1
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


type JournalEntry = JournalAddV1 | JournalForgetV1
"""A record as the file holds it."""
type ReplayEntry = JournalAddV1 | Forget
"""A record with its forgotten statements open."""


def _associated(
    key_id: str, user_id: str, at_ms: int, statement_count: int, version: int = JOURNAL_VERSION,
) -> bytes:
    """What a sealed forget is bound to, besides its key: ``version`` is its journal's."""
    return json.dumps({
        "at_ms": at_ms, "format": JOURNAL_FORMAT, "key_id": key_id,
        "statement_count": statement_count, "user_id": user_id, "version": version,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def journal_version(entries: Iterable[ReplayEntry]) -> Literal[2, 3]:
    """The version a journal of ``entries`` is written in: `JOURNAL_VERSION` when an Add
    withholds a ``forgotten_value`` range (an earlier release would replay it as an ordinary
    range), else `PLAIN_VERSION`, which earlier releases read too."""
    return JOURNAL_VERSION if any(
        isinstance(entry, JournalAddV1) and any(
            withheld.reason == FORGOTTEN_VALUE for withheld in entry.withheld)
        for entry in entries) else PLAIN_VERSION


def _packed(vector: Iterable[float]) -> str:
    values = tuple(vector)
    return base64.b64encode(struct.pack(f"<{len(values)}d", *values)).decode("ascii")


def _unpacked(encoded: str) -> tuple[float, ...]:
    """The floats of a sealed vector.

    Raises:
        QuoteMemError: ``parity_mismatch`` when it is no nonzero run of 64-bit floats.
    """
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raw = b""
    if not raw or len(raw) % 8:
        raise QuoteMemError("parity_mismatch", "A sealed forget holds a malformed vector")
    values = struct.unpack(f"<{len(raw) // 8}d", raw)
    if not any(values):
        raise QuoteMemError("parity_mismatch", "A sealed forget holds a malformed vector")
    return values


def _sealed_statement(statement: str, vectors: ForgottenVectors | None) -> dict[str, Any]:
    if vectors is None:
        return JournalStatementV1(statement=statement).model_dump(mode="json", exclude_none=True)
    kept = bool(vectors.values) and bool(vectors.values_space)
    return JournalStatementV1(
        statement=statement, vector=_packed(vectors.vector), space=vectors.space,
        values=[_packed(value) for value in vectors.values] if kept else [],
        values_space=vectors.values_space if kept else None, forms=vectors.forms,
        stated=vectors.stated, with_message=vectors.with_message, bearer=vectors.bearer,
    ).model_dump(mode="json", exclude_none=True)


def _opened_statement(value: object) -> tuple[str, ForgottenVectors | None]:
    """One sealed statement and its vectors.

    Raises:
        QuoteMemError: ``parity_mismatch`` when it is malformed.
    """
    try:
        item = JournalStatementV1.model_validate(value)
    except ValidationError:
        raise QuoteMemError("parity_mismatch",
                            "A sealed forget does not hold its statements") from None
    if (item.vector is None) != (item.space is None) or bool(item.values) != (
            item.values_space is not None) or (item.values and item.vector is None):
        raise QuoteMemError("parity_mismatch", "A sealed forget does not hold its statements")
    if item.vector is None or item.space is None:
        return item.statement, None
    return item.statement, ForgottenVectors(
        _unpacked(item.vector), item.space, tuple(_unpacked(value) for value in item.values),
        item.values_space or "", item.forms, item.stated, item.with_message, item.bearer)


def seal_forget(key: JournalKey, forget: Forget,
                version: int = JOURNAL_VERSION) -> JournalForgetV1:
    """``forget`` with its statements and their vectors sealed under ``key`` for a journal
    of ``version``."""
    if not forget.statements or not all(forget.statements):
        raise QuoteMemError("schema_invalid", "A forget needs at least one nonempty statement")
    plaintext = json.dumps([
        _sealed_statement(statement, vectors)
        for statement, vectors in zip(forget.statements, forget.carried(), strict=True)
    ], ensure_ascii=False).encode("utf-8")
    return JournalForgetV1(
        user_id=forget.user_id, at_ms=forget.at_ms, statement_count=len(forget.statements),
        sealed=key.seal(plaintext, _associated(
            key.key_id, forget.user_id, forget.at_ms, len(forget.statements), version)),
    )


def open_forget(
    key: JournalKey, record: JournalForgetV1, version: int = JOURNAL_VERSION,
) -> Forget:
    """The statements of a sealed forget written in a journal of ``version``, with their
    vectors.

    Raises:
        QuoteMemError: ``parity_mismatch`` when the record fails authentication or its
            statements differ from its count.
    """
    plaintext = key.open(record.sealed, _associated(
        key.key_id, record.user_id, record.at_ms, record.statement_count, version))
    try:
        value: object = json.loads(plaintext)
    except ValueError:
        value = None
    if not isinstance(value, list) or len(cast(list[object], value)) != record.statement_count:
        raise QuoteMemError("parity_mismatch", "A sealed forget does not hold its statements")
    items = cast(list[object], value)
    # Statement-only exports seal a list of strings under the same journal
    # version and associated data. Never accept a mixture of both encodings.
    if all(isinstance(item, str) and item for item in items):
        return Forget(record.user_id, record.at_ms, tuple(cast(list[str], items)))
    opened = [_opened_statement(item) for item in items]
    vectors = tuple(vector for _, vector in opened)
    return Forget(record.user_id, record.at_ms, tuple(statement for statement, _ in opened),
                  vectors if any(vector is not None for vector in vectors) else ())


def count(entries: Iterable[JournalEntry]) -> JournalCountsV1:
    """The counts of ``entries``."""
    adds = forgets = messages = content = withheld = erased = statements = retired = 0
    for entry in entries:
        if isinstance(entry, JournalAddV1):
            adds += 1
            messages += len(entry.messages)
            content += sum(len(message.content.encode("utf-8")) for message in entry.messages)
            withheld += len(entry.withheld)
            erased += entry.erased_parts
            retired += len(entry.retired)
        else:
            forgets += 1
            statements += entry.statement_count
    return JournalCountsV1(
        adds=adds, forgets=forgets, messages=messages, content_bytes=content,
        withheld_spans=withheld, erased_parts=erased, forget_statements=statements,
        retired_ranges=retired,
    )


def _line(record: _Record) -> bytes:
    return (json.dumps(
        record.model_dump(mode="json", exclude_none=True), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"),
    ) + "\n").encode("utf-8")


def write_journal(
    path: Path, header: JournalHeaderV1, entries: Iterable[ReplayEntry], key: JournalKey,
) -> JournalEndV1:
    """Write a complete journal atomically; never replaces an existing file.

    Every forget is sealed under ``key``, which ``header.encryption`` must name.
    The file is staged beside ``path`` (mode 0600), synced and linked into place.

    Returns:
        The ``end`` record written.

    Raises:
        QuoteMemError: ``operation_conflict`` when ``path`` exists; ``binding_mismatch``
            when the header names another key.
        OSError: When the file cannot be written.
    """
    if header.encryption != key.encryption:
        raise QuoteMemError("binding_mismatch", "The journal header names another key")
    if path.exists() or path.is_symlink():
        raise QuoteMemError("operation_conflict", "The journal file already exists; name a new one")
    staged = path.with_name(f".{path.name}.{os.getpid()}.partial")
    if staged.exists() or staged.is_symlink():
        staged.unlink()
    digest = hashlib.sha256()
    kept: list[JournalEntry] = []
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            for item in (header, *entries):
                record = (seal_forget(key, item, header.version) if isinstance(item, Forget)
                          else _reviews(item, key, seal=True) if isinstance(item, JournalAddV1)
                          else item)
                line = _line(record)
                digest.update(line)
                stream.write(line)
                if not isinstance(record, JournalHeaderV1):
                    kept.append(record)
            end = JournalEndV1(counts=count(kept), sha256=digest.hexdigest())
            stream.write(_line(end))
            stream.flush()
            os.fsync(stream.fileno())
        # A hard link fails when ``path`` appeared meanwhile, so nothing is replaced.
        os.link(staged, path)
    finally:
        staged.unlink(missing_ok=True)
    return end


@dataclass(frozen=True)
class Journal:
    """A complete, verified journal."""

    header: JournalHeaderV1
    entries: tuple[JournalEntry, ...]
    end: JournalEndV1

    @property
    def sha256(self) -> str:
        """The digest that identifies this journal's content."""
        return self.end.sha256

    @property
    def sealed(self) -> bool:
        """Whether any record needs the key to be read."""
        return any(isinstance(entry, JournalForgetV1) or entry.sealed_ids or any(
            message.sealed_reviews for message in entry.messages) for entry in self.entries)

    def open(self, key: JournalKey | None) -> tuple[ReplayEntry, ...]:
        """Every record, with the forgotten statements opened under ``key``.

        ``key`` may be None only for a journal without forgets.

        Raises:
            QuoteMemError: ``input_required`` when the journal needs a key and has none;
                ``secret_rejected`` when ``key`` is not the header's;
                ``parity_mismatch`` when a sealed record fails authentication.
        """
        if key is None:
            if self.sealed:
                raise QuoteMemError("input_required", "The journal's forgets need its key")
        elif key.key_id != self.header.encryption.key_id:
            raise QuoteMemError("secret_rejected", "The key is not this journal's key")
        return tuple(
            open_forget(cast(JournalKey, key), entry, self.header.version)
            if isinstance(entry, JournalForgetV1)
            else _reviews(entry, key, seal=False)
            for entry in self.entries
        )


def _parse(raw: bytes) -> dict[str, Any]:
    try:
        value: object = json.loads(raw)
    except (ValueError, RecursionError):
        raise QuoteMemError("schema_invalid", "A journal line is not JSON") from None
    if not isinstance(value, dict):
        raise QuoteMemError("schema_invalid", "A journal line is not a JSON object")
    return cast(dict[str, Any], value)


def _lines(path: Path) -> Iterator[bytes]:
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        yield from stream


def read_journal(path: Path) -> Journal:
    """Read and verify a journal.

    Raises:
        QuoteMemError: ``schema_invalid`` for an unknown format, a newer version, an
            unknown record, a malformed line or a journal without its ``end``;
            ``parity_mismatch`` when the digest or counts differ.
        OSError: When the file cannot be read or is not private.
    """
    digest = hashlib.sha256()
    header: JournalHeaderV1 | None = None
    entries: list[JournalEntry] = []
    end: JournalEndV1 | None = None
    try:
        for raw in _lines(path):
            if end is not None:
                raise QuoteMemError("schema_invalid", "The journal continues after its end")
            fields = _parse(raw)
            kind = fields.get("type")
            if header is None:
                if kind != "header" or fields.get("format") != JOURNAL_FORMAT:
                    raise QuoteMemError("schema_invalid", "This is not a QuoteMem source journal")
                if fields.get("version") not in READABLE_VERSIONS:
                    raise QuoteMemError(
                        "schema_invalid", "The journal has a version this release cannot read",
                    )
                header = JournalHeaderV1.model_validate_json(raw)
            elif kind == "add":
                entries.append(JournalAddV1.model_validate_json(raw))
            elif kind == "forget":
                entries.append(JournalForgetV1.model_validate_json(raw))
            elif kind == "end":
                end = JournalEndV1.model_validate_json(raw)
                continue
            else:
                raise QuoteMemError("schema_invalid", "The journal has an unknown record type")
            digest.update(raw)
    except ValidationError:
        raise QuoteMemError("schema_invalid", "A journal record is malformed") from None
    if header is None or end is None:
        raise QuoteMemError("schema_invalid", "The journal is incomplete: it has no end record")
    if end.sha256 != digest.hexdigest() or end.counts != count(entries):
        raise QuoteMemError("parity_mismatch", "The journal differs from its end record")
    if not header.store.demo and any(
            isinstance(entry, JournalAddV1) and entry.finished for entry in entries):
        raise QuoteMemError("binding_mismatch", "A sample record requires a demo journal")
    return Journal(header, tuple(entries), end)
