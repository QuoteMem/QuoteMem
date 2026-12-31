"""``quotemem rebuild``: make a new agent store from an old one's source journal.

Use rebuild for example to change the embedding model or review. It reads a store this
release opens or a journal this release wrote: a journal another release wrote (its header's
``aml_version``, ``journal.require_release``) or a store with another store contract
(``export.require_store_release``) is refused before anything is written, as is a folder in
which a forget has not ended (``export.require_exportable``). The rebuild
replays what the user said through the current code into a new data directory, so every
derived record (memories, vectors, judge records, indexes) is made again by this release.
Finished demo records are restored together from their journal locators and stored vectors.

What nobody names on the command line stays as the old folder has it: the privacy setting and
what it kept, the review, the Add mode, the vector size, the main user and the datasets, which
are users of their own. Data that was kept earlier and is hidden now goes along and stays
hidden; only ``--privacy-data off`` leaves it out.

1. The old store is exported (``quotemem.agent.export``) into
   ``<new>/rebuild/journal.jsonl``, its forgotten statements sealed under a new
   key in ``<new>/rebuild/journal.key``; or a journal file is verified, its
   sealed statements opened with the key the caller names (``--key-file`` or
   ``--passphrase-env``), and copied there. The old store is read only. A journal
   whose forgets cannot be opened is refused: a rebuild never skips a forget.
2. The plan is printed before any provider call: Adds, forget statements, content
   bytes, an estimate of the model calls, the settings of the new folder, what goes along and
   what does not (``agent.rebuild_folder``).
3. The new store is opened with the bench composition behind the agent gateway, on
   a loopback port with the store's token, exactly as ``quotemem serve`` runs it. The
   gateway normalizes each replayed Add under the new store's Add mode, so a user
   message's speaker metadata follows that mode's rule (``quotemem.agent.ingest``).
   The records are sent in the order the old store took them (``in_time_order``):
   every Add in the journal's order, with its original user, session and request ids
   and message timestamps, and every forget at its place in time among them, before
   the first Add ingested after it. A forget is never moved after an Add the old
   store took in later, so a fact the user stated again after a forget meets the
   forget the old store had carried out, never one replayed after its restatement.
   No forgotten statement and no forgotten value is sent to a provider again: the
   replay never runs a forget by statement, whose Search would embed the statement,
   whose pick would read it whole and whose confirmation would embed its values. Each
   statement is tombstoned over the user's withheld markers
   (``AgentStore.forget_withheld``, a forget of sentences seeded with it), the tombstone
   carrying the old store's vector of it and its value vectors (``journal.ForgottenVectors``)
   when the new store embeds in the same space, else a vector near no text and no values,
   then forgotten over the Evidence of the user's Adds replayed before it
   (``AgentStore.forget_earlier``, as the safety pass below; the old store's forget withheld
   the words that stated it, so this mostly finds nothing): a candidate is found by the
   tombstone's vector and by words, picked with the statement's value hidden
   (``forget_admission.masked_forgotten``) and taken when it carries the value
   (``carries_forgotten``). In another space only words find candidates and the relearn
   check reads the statement by words and the judge alone. So the new
   store holds the old one's tombstones and forget shadow (a later restatement is
   treated as the old store treated it: every message keeps the time the old store received
   it (``AgentStore.replaying``) and every forget its own) and reads a
   part holding a marker, as the old
   store read the part whose words it withheld, as no Search hit. An Add after the
   user's forget whose words the old store withheld as a restatement, or whose part an
   erasure emptied, has that tombstoning repeated right after it (``late_markers``), so
   its markers are no Search hit either. Right after
   the Add a journal ``retired`` range names (``after``), the memories that quote
   those words are ended as the old store held them (``AgentStore.retire``): a
   memory whose successor the user asked to forget stays a past state, not a
   current one, although the words that ended it are withheld from the replay,
   and the later Adds meet it ended, as they did in the old store. When the old
   store is a data directory, the export's skipped counts are printed first
   (``unplaced_retired`` and ``ambiguous_retired`` are ended memories the rebuild
   cannot name, which the replay may bring back as current). What the old store held when
   it was exported is no candidate of a replayed forget (``held_ranges``,
   ``AgentStore.held_memories``, below). After the last record a
   safety pass (``safety_pass``) replays every forget once more, in time order: each
   statement is forgotten again over the Evidence of its user's Adds the old store
   took at or before it alone (``AgentStore.forget_earlier``) and tombstoned over
   the markers the export inserted (``AgentStore.forget_withheld``). A name or topic
   shared with the forgotten fact can propose a candidate. The store checks the
   proposed changes against the evidence of the earlier Adds. A memory drawing
   on a later Add is outside that replay.
   What the old store held when it was exported is no candidate (``held_ranges``,
   ``AgentStore.held_memories``): a memory the replay drew with the statement and the
   quoted words of one the journal names as ``held`` stays, as the old store kept it
   through every forget, so the rebuilt store lists the old store's memories.
4. After each record ``<new>/rebuild/state.json`` records the next one, beside what the new
   folder is made with: a rebuild that goes on asks the command line and the variables for none
   of it a second time, and refuses a flag or a ``--from`` that says something else. An
   interrupted rebuild resumes there when run again with the same ``--to``; the
   record in flight is sent again, which an Add's request id makes idempotent, and
   its retirement runs again, which finds nothing left to end. The safety pass is
   complete only with the rebuild and runs again whole when resumed; a repeat finds
   nothing left to forget. A
   resumed rebuild of a journal file needs the same key again. On completion the
   state is marked complete and the journal copy and its rebuild key are deleted
   (``drop_copy``), also by the next command or start where a rebuild ended between the two.
   The copy holds words that a forget of the new folder does not reach, so no service starts on
   an unfinished rebuild (``settle``).
5. The photos the export wrote beside the journal (``<journal>.photos``,
   ``agent.photo_transfer``) are copied with it and, once every record and the safety pass
   are done, attached to the matching live subjects of the new store
   (``SubjectPhotos.adopt``): a subject is matched by its type and the original messages its
   memories quote, never by its old id or a name. A photo whose subject the new store does
   not hold is dropped. Memory photos require a unique exact passage match for every
   selection and a match for every tag. No photo is sent to a provider.

A rebuild never writes into a data directory that holds anything but its own
unfinished rebuild.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import shutil
import sys
import time
import warnings
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, cast

import httpx
from pydantic import ConfigDict, Field, TypeAdapter, ValidationError

from quotemem.agent.admin import AgentStore
from quotemem.agent.export import (
    ExportResult,
    check_stopped_store,
    check_store_release,
    export_store,
    hidden_forgets,
    listed_texts,
    rebuilt_users,
    require_exportable,
    store_change_seq,
)
from quotemem.agent.journal import (
    FORGOTTEN_CONVERSATION,
    FORGOTTEN_MESSAGE,
    Forget,
    Journal,
    JournalAddV1,
    JournalFinishedV1,
    JournalMessageV1,
    JournalStoreV1,
    ReplayEntry,
    read_journal,
    require_release,
    running_release,
)
from quotemem.agent.journal_key import JournalKey, KeySource, key_for, write_key_file
from quotemem.agent.person_replay import MissedPersonV1
from quotemem.agent.photo_transfer import read_sidecar, sidecar_path
from quotemem.agent.photos import PHOTOS_FILE, SubjectPhotos
from quotemem.agent.privacy import refuse_unfinished
from quotemem.agent.probe import probe_embedding, probe_providers
from quotemem.agent.rebuild_folder import GoesAlong, goes_along
from quotemem.agent.routing import RoutedAsyncClient, RoutedClient
from quotemem.agent.secret_registry import store_key
from quotemem.agent.secrets import (
    REDACTION,
    SecretMatcher,
    ValueKey,
    is_short,
    mask_across,
    secret_spans_across,
    span_values,
)
from quotemem.agent.serve import AgentServeOptions, AgentService, compose
from quotemem.agent.settings import (
    agent_provider_config,
    stored_identity,
    stored_provider_config,
)
from quotemem.agent.users import MAIN_USER_FILE, kept_main_user, saved_main_user
from quotemem.api.memory_list import MemoryListV1
from quotemem.api.memory_retire import QuotedRange
from quotemem.core.clock import now_ms as _now_ms
from quotemem.core.entities import EndedV1
from quotemem.core.errors import OtherRelease, QuoteMemError
from quotemem.core.extraction_policy import AddMode, ReviewMode
from quotemem.core.platform_files import (
    OF_THE_SYSTEM,
    OWNER_LOCK_NAME,
    REBUILD_FILES,
    ensure_private_directory,
    open_private_file,
    rebuild_file_name,
)
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.request_budget import DEFAULT_REQUEST_CONTRACT_VERSION
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL, PrivacyPosition
from quotemem.core.service_log import LOG_FOLDER
from quotemem.core.settings import (
    KEEP,
    OFF,
    PRIVACY_DATA,
    SWITCHES,
    TABLE,
    Settings,
    Value,
    carry,
    read_start,
)
from quotemem.core.terminal import notice, say, stream
from quotemem.core.time_zone import in_calendar
from quotemem.providers.config import AGENT_JOB_ID, DEFAULT_ADD_MODE, ProviderConfig
from quotemem.service.listener import UvicornListener
from quotemem.store.metadata import StrictModel

STATE_FORMAT: Final = "quotemem-rebuild-state"
CHAT_CALLS_PER_ADD: Final = 2
"""Extraction plus the judge's state-change check; supplements and retries add more."""
EMBEDDING_CALLS_PER_ADD: Final = 2
"""The stored sentences and the memories made from them."""
CALLS_PER_FORGET_STATEMENT: Final = 1
"""At most one judge pick per statement, which reads it with its value hidden; a forgotten
statement is never embedded."""
RETRY_ATTEMPTS: Final = 8
"""Sends of one record before the rebuild stops and leaves it for a resume."""
_RETRYABLE_STATUS: Final = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
_MAX_RETRY_SECONDS: Final = 60.0
DRAIN_SECONDS: Final = 900.0
"""How long the new store may take to finish its background work (the forgets' upkeep after
the safety pass) and close. A 5k-memory store with forgets took more than a minute; a
rebuild that already wrote every record waits rather than end with an error."""


NO_TEXTS: Final = (
    "A journal holds no text of these memories. To read them here, run the plan with --from "
    "naming the old data folder while no service uses it.")


TOLD_SINCE: Final = ("What the old folder was told after this rebuild began. To take it along, "
                     "start again with a new --to.")


class RebuildMadeV1(StrictModel):
    """What the new folder of a rebuild is made with, fixed when the rebuild begins.

    Attributes:
        dimensions: The vector size of its store.
        add_mode: Its Add mode.
        review: Its review.
        privacy_data: What ``--privacy-data`` said; None when nobody named it, and the new
            folder has the old one's setting (``core.settings.carry``).
        carried_over: What goes along of the old folder, in words (``agent.rebuild_folder``).
        not_carried_over: What does not.
        source_seq: The change count of the old store when it was exported; None for a journal.
        source_store: Which store that is (``stored_identity``); None for a journal.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    dimensions: Literal[1024, 2048]
    add_mode: AddMode
    review: ReviewMode
    privacy_data: PrivacyPosition | None = None
    carried_over: list[str]
    not_carried_over: list[str]
    source_seq: int | None = None
    source_store: str | None = None
    demo: bool = Field(default=False, exclude_if=lambda value: not value)


class _Checkpoint(StrictModel):
    """The progress record shared by all rebuilds."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format: Literal["quotemem-rebuild-state"] = STATE_FORMAT
    version: Literal[1] = 1
    journal_sha256: str
    total: int = Field(ge=0)
    next: int = Field(ge=0)
    complete: bool = False
    started_at_ms: int
    updated_at_ms: int


class RebuildStateV1(_Checkpoint):
    """``<new>/rebuild/state.json``: where an unfinished rebuild resumes."""

    made: RebuildMadeV1
    next_person: int = Field(default=0, ge=0, exclude_if=lambda value: not value)
    missed_people: list[MissedPersonV1] = Field(default_factory=list[MissedPersonV1],
                                                exclude_if=lambda value: not value)


_STATE: Final[TypeAdapter[RebuildStateV1 | _Checkpoint]] = TypeAdapter(RebuildStateV1 | _Checkpoint)


@dataclass(frozen=True)
class RebuildPlan:
    """What a rebuild will send and roughly what it costs."""

    adds: int
    forget_statements: int
    messages: int
    content_bytes: int
    resume_at: int
    total: int
    made: RebuildMadeV1
    settings: tuple[str, ...] = ()
    """The settings of the new folder, in words (``core.settings.Snapshot.lines``)."""
    source_removed: tuple[str, ...] = ()
    texts: Mapping[str, str] | None = field(default=None, repr=False)
    """What the old store's listing shows of ``source_removed``; None without that store."""

    finished: int = 0
    finished_bytes: int = 0

    def estimate(self) -> dict[str, object]:
        """The plan as a JSON document: counts, call estimates, what the new folder is made
        with, what goes along of the old one and what does not, and the memories at risk,
        with their text where the old store is at hand. A journal holds none."""
        remaining = self.total - self.resume_at
        ordinary = self.adds - self.finished
        lost: dict[str, object] = {} if not self.source_removed else {
            "source_removed_note": NO_TEXTS} if self.texts is None else {
            "source_removed_memories": [
                {"memory_id": key, "statement": self.texts.get(key)}
                for key in self.source_removed]}
        return {
            "status": "rebuild_plan", "adds": self.adds,
            "forget_statements": self.forget_statements, "messages": self.messages,
            "content_bytes": self.content_bytes, "records": self.total,
            "resume_at": self.resume_at, "remaining_records": remaining,
            "add_mode": self.made.add_mode, "review": self.made.review,
            "embedding_dimensions": self.made.dimensions, "settings": list(self.settings),
            "carried_over": self.made.carried_over,
            "not_carried_over": self.made.not_carried_over,
            "source_removed_count": len(self.source_removed),
            "source_removed_memory_ids": list(self.source_removed),
            **({"warning": "A forget removed some or all of these memories' original words. "
                           "Only the words left can support a new reading."}
               if self.source_removed else {}),
            **lost,
            **({"finished_records": self.finished} if self.finished else {}),
            "estimated_chat_calls": 0 if self.made.demo and not ordinary else (
                ordinary * CHAT_CALLS_PER_ADD
                + self.forget_statements * CALLS_PER_FORGET_STATEMENT),
            "estimated_embedding_calls": ordinary * EMBEDDING_CALLS_PER_ADD,
            "estimated_input_tokens": (self.content_bytes - self.finished_bytes) // 4
            * CHAT_CALLS_PER_ADD,
            "note": "Estimates assume about two chat calls per Add; resumed records are "
                    "answered from the new store without new calls",
        }


@dataclass(frozen=True)
class RebuildOptions:
    """Nonsecret options of one rebuild.

    Attributes:
        source: The old data directory, or a journal file.
        target: The new data directory; empty, absent or an unfinished rebuild.
        dimensions: The new store's vector dimension; None keeps the old store's.
        add_mode: The new store's Add mode; None keeps the old store's.
        review: The new store's review; None reads ``QUOTEMEM_REVIEW``, then keeps the old
            store's. A rebuild is how a store moves to another review.
        dry_run: Print the plan and stop before opening the new store.
        request_timeout_seconds: The budget of one Add or forget.
        privacy_data: What ``--privacy-data`` says; None keeps the old folder's setting and all
            it kept. Only ``off`` leaves out what was kept: every recognized value of each Add,
            across its messages, and of each forgotten statement is hidden before it is sent
            (`add_body`, `replay`), and the new folder holds nothing from a Keep. The variable
            ``QUOTEMEM_PRIVACY_DATA`` acts as in a start of the service: ``off`` hides.
    """

    source: Path
    target: Path
    dimensions: Literal[1024, 2048] | None = None
    add_mode: AddMode | None = None
    review: ReviewMode | None = None
    dry_run: bool = False
    request_timeout_seconds: float = 600.0
    privacy_data: PrivacyPosition | None = None

    @property
    def removes(self) -> bool:
        """Whether what was kept is left out."""
        return self.privacy_data == OFF


def _rebuild_dir(target: Path) -> Path:
    return target / "rebuild"


def _preparing(target: Path) -> Path:
    """A file that stands in the new folder from the first thing `prepare` writes there until the
    state is written: until then the files with a name of `_WRITTEN` are that preparation's."""
    return _rebuild_dir(target) / "preparing"


_WRITTEN: Final = frozenset({
    Path(MAIN_USER_FILE), *(Path(setting.kept_in) for setting in TABLE.values()
                            if setting.kept_in is not None),
    *(Path("rebuild", name) for name in REBUILD_FILES)})
"""What a preparation writes into the new folder."""


def _found_in(target: Path) -> tuple[list[Path], Path | None]:
    """The files in the new folder that a preparation left there, and one that is something else,
    if there is any. The log and the lock of a start that the cut preparation refused are
    neither: they stay."""
    prepared = _preparing(target).exists()
    left: list[Path] = []
    for path in target.rglob("*"):
        if path.name in OF_THE_SYSTEM or path.is_dir() and not path.is_symlink():
            continue
        named = path.relative_to(target)
        if prepared and named.with_name(rebuild_file_name(named.name)) in _WRITTEN:
            left.append(path)
        elif not (prepared and (named.parts[0] == LOG_FOLDER
                                or named == Path("workspace", OWNER_LOCK_NAME))):
            return left, named
    return left, None


def _write_state(target: Path, state: RebuildStateV1) -> None:
    path = _rebuild_dir(target) / "state.json"
    staged = path.with_name("state.json.tmp")
    staged.unlink(missing_ok=True)
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(state.model_dump_json() + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staged, path)


def _checkpoint(target: Path) -> _Checkpoint | None:
    path = _rebuild_dir(target) / "state.json"
    if not (path.exists() or path.is_symlink()):
        return None
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        try:
            state = _STATE.validate_json(stream.read())
        except ValidationError:
            raise QuoteMemError("operation_conflict", "The rebuild state is unreadable.") from None
    if state.complete and state.next != state.total:
        raise QuoteMemError("operation_conflict", "The rebuild state is inconsistent.")
    return state


def _target_state(target: Path) -> RebuildStateV1 | None:
    """Only a current store with a recorded plan can continue a rebuild."""
    from quotemem.agent.demo_control import installation

    state = _checkpoint(target)
    if state is None:
        return None
    if not isinstance(state, RebuildStateV1):
        if state.complete:
            raise QuoteMemError("operation_conflict", "This rebuild has already completed.")
        raise _unfinished(target, resumable=True)
    if state.made.demo != bool(installation(target)) and not can_restore_demo(target):
        raise QuoteMemError("binding_mismatch", "The rebuild folder belongs to another mode")
    try:
        check_store_release(target, resuming=True)
    except QuoteMemError as error:
        if error.code != "workspace_locked":
            raise
        raise QuoteMemError("workspace_locked", TARGET_IN_USE) from None
    return state


def can_restore_demo(folder: Path) -> bool:
    """Only a pristine, verified demo plan may receive a new demo marker."""
    if folder.is_symlink() or folder.is_junction():
        return False
    for path in folder.rglob("*"):
        if path.is_symlink() or path.is_junction():
            return False
        if path == _rebuild_dir(folder) and path.is_dir():
            continue
        if not path.is_file() or path.relative_to(folder) not in _WRITTEN:
            return False
    state = _checkpoint(folder)
    if (not isinstance(state, RebuildStateV1) or not state.made.demo
            or state.next or state.complete):
        return False
    journal = read_journal(_rebuild_dir(folder) / "journal.jsonl")
    return journal.header.store.demo and journal.sha256 == state.journal_sha256


def _copy(target: Path) -> list[Path]:
    """What is there of the things that a rebuild deletes at its end: the journal it was made
    from, with its photos and its key, and the mark of its preparation."""
    return [path for name in ("journal.jsonl", "journal.jsonl.photos", "journal.key", "preparing")
            if (path := _rebuild_dir(target) / name).exists()]


def drop_copy(target: Path) -> bool:
    """Delete the `_copy` of a complete rebuild of ``target``; whether anything of it was there."""
    left = _copy(target)
    for path in left:
        path.unlink()
    return bool(left)


def _unfinished(folder: Path, *, resumable: bool) -> QuoteMemError:
    advice = ("Run the same `quotemem rebuild` command with the version that started it."
              if resumable else "Run it with a new --to.")
    return QuoteMemError(
        "operation_conflict", f"The rebuild into {folder} is not finished. {advice}")


def require_prepared(folder: Path) -> None:
    """A database found before the rebuild commits its state belongs to another store."""
    if _preparing(folder).exists() and not (_rebuild_dir(folder) / "state.json").is_file():
        raise _unfinished(folder, resumable=False)


def require_complete(folder: Path) -> None:
    """Keep a partial replay private until its writer finishes the forget pass."""
    state = _checkpoint(folder)
    if state is None:
        if _copy(folder):
            raise _unfinished(folder, resumable=_found_in(folder)[1] is None)
    elif not state.complete:
        raise _unfinished(folder, resumable=True)


def settle(folder: Path) -> None:
    """What a start of the service owes the rebuild that made ``folder``, if one did.

    Raises:
        QuoteMemError: ``operation_conflict`` while the rebuild is unfinished.
    """
    if not _copy(folder):
        return
    require_complete(folder)
    drop_copy(folder)


def in_time_order(entries: tuple[ReplayEntry, ...]) -> tuple[ReplayEntry, ...]:
    """The records in the order the store took them: the order a rebuild replays.

    The Adds keep the journal's order (the store's commit order). The forgets, by
    ``at_ms`` (stably, so two at one time keep the journal's order), each go before the
    first Add ingested after it (``ingested_at_ms`` greater than its ``at_ms``); an Add
    ingested at the same millisecond came first. A journal lists every forget after
    every Add, and a statement forget, a forget of sentences and a forget a rebuild
    tombstoned over withheld markers are all forgets alike. A deleted user leaves no
    record to place: the deletion erased their Adds and tombstones.
    """
    waiting = deque(sorted((entry for entry in entries if isinstance(entry, Forget)),
                           key=lambda forget: forget.at_ms))
    ordered: list[ReplayEntry] = []
    for entry in entries:
        if isinstance(entry, Forget):
            continue
        while waiting and waiting[0].at_ms < entry.ingested_at_ms:
            ordered.append(waiting.popleft())
        ordered.append(entry)
    ordered.extend(waiting)
    return tuple(ordered)


RESTATED_FORGOTTEN: Final = "restated_forgotten"
"""The reason of a range an Add withheld as a restatement of a forgotten fact."""
LATE_REASONS: Final = frozenset({RESTATED_FORGOTTEN, "forgotten_value"})
"""The reasons of ranges an Add withheld for a forget that came before it was stored: a
restatement of a forgotten fact, and a kept value a forget marked
(``core.forgotten_values``)."""


def late_markers(entries: tuple[ReplayEntry, ...]) -> dict[int, Forget]:
    """The Adds whose withheld markers no replayed forget reaches, by replay position.

    A forget tombstoned over withheld markers (``AgentStore.forget_withheld``) withholds
    the markers the user's Adds hold when it is replayed. The old store also withheld,
    after a forget, the words of a later Add that restated the forgotten fact (reason
    ``restated_forgotten``), the kept values a forget marked that the Add said before it
    (``forgotten_value``) and the parts a privacy erasure emptied; replayed in time
    order, such an Add comes after every forget that could withhold its markers. Each
    one after a forget of its user maps to the user's latest forget before it, whose last
    statement's replay is repeated right after the Add, so its markers are withheld as the
    old store withheld those words, under a tombstone the user already has.
    ``entries`` are in replay order (``in_time_order``).
    """
    latest: dict[str, Forget] = {}
    found: dict[int, Forget] = {}
    for index, entry in enumerate(entries):
        if isinstance(entry, Forget):
            latest[entry.user_id] = entry
        elif entry.user_id in latest and (entry.erased_parts or any(
                span.reason in LATE_REASONS for span in entry.withheld)):
            found[index] = latest[entry.user_id]
    return found


def _replay_contents(entry: JournalAddV1, hide: SecretMatcher | None) -> list[str]:
    """Use the same credential projection for replay and its source coordinates."""
    contents = [message.content for message in entry.messages]
    if hide is None:
        return contents
    masked = mask_across(contents, hide)
    for ordinal, message in enumerate(entry.messages):
        if not message.markers or masked[ordinal] == message.content:
            continue
        # A retained credential label can cause the detector to redact the
        # journal's placeholder. Keep its redaction and restore the marker
        # only if that substitution accounts for the entire difference.
        pieces = message.content.split(WITHHELD_MARKER)
        inserted = set(message.markers)
        spans = [REDACTION if n in inserted else WITHHELD_MARKER
                 for n in range(len(pieces) - 1)]
        if masked[ordinal] == pieces[0] + "".join(
                mark + piece for mark, piece in zip(spans, pieces[1:], strict=True)):
            masked[ordinal] = pieces[0] + "".join(
                (REDACTION if n in inserted else "") + WITHHELD_MARKER + piece
                for n, piece in enumerate(pieces[1:]))
    return masked


def marker_ranges(
    entries: tuple[ReplayEntry, ...], hide: SecretMatcher | None,
) -> dict[str, frozenset[QuotedRange]]:
    """Locate only export's markers, after masking has shifted the message bytes."""
    found: dict[str, set[QuotedRange]] = {}
    marker = WITHHELD_MARKER.encode()
    for entry in entries:
        if (isinstance(entry, Forget) or entry.finished
                or not any(message.markers for message in entry.messages)):
            continue
        contents = _replay_contents(entry, hide)
        for ordinal, message in enumerate(entry.messages):
            if not message.markers:
                continue
            pieces = contents[ordinal].encode().split(marker)
            if len(pieces) != message.content.count(WITHHELD_MARKER) + 1 or (
                    max(message.markers) >= len(pieces) - 1):
                raise QuoteMemError("parity_mismatch", "A replay marker changed place")
            wanted = set(message.markers)
            at = 0
            for number, piece in enumerate(pieces[:-1]):
                at += len(piece)
                if number in wanted:
                    found.setdefault(entry.user_id, set()).add(QuotedRange(
                        entry.session_id, entry.request_id, ordinal, at, at + len(marker)))
                at += len(marker)
    return {user: frozenset(ranges) for user, ranges in found.items()}


def held_ranges(
    entries: tuple[ReplayEntry, ...],
) -> dict[str, frozenset[tuple[QuotedRange, str]]]:
    """Per user, each ``held`` range of the journal's Adds as a quoted range of the new store
    (a replayed message's position in its Add is its ordinal there) with its statement
    digest: the memories the old store held when it was exported."""
    found: dict[str, set[tuple[QuotedRange, str]]] = {}
    for entry in entries:
        if isinstance(entry, JournalAddV1):
            for span in entry.held:
                found.setdefault(entry.user_id, set()).add((QuotedRange(
                    entry.session_id, entry.request_id, span.message, span.byte_start,
                    span.byte_end, fragment=span.fragment), span.statement))
    return {user: frozenset(ranges) for user, ranges in found.items()}


def held_quotes(
    held: dict[str, frozenset[tuple[QuotedRange, str]]],
) -> dict[str, frozenset[tuple[str, str, int, int, int]]]:
    """Only intact quotes can count for a different statement in the safety pass."""
    return {user: frozenset((item.session_id, item.request_id, item.ordinal, item.byte_start,
                             item.byte_end) for item, _ in ranges if not item.fragment)
            for user, ranges in held.items()}


def partly_withheld(entries: tuple[ReplayEntry, ...]) -> dict[str, frozenset[tuple[str, str]]]:
    """Per user, the (session id, request id) of the Adds whose words the old store withheld
    in part: the safety pass forgets a memory drawn only from them that no held memory's words
    reach (``AgentStore.forget_earlier``)."""
    found: dict[str, set[tuple[str, str]]] = {}
    for entry in entries:
        if isinstance(entry, JournalAddV1) and entry.withheld:
            found.setdefault(entry.user_id, set()).add((entry.session_id, entry.request_id))
    return {user: frozenset(adds) for user, adds in found.items()}


type Safety = tuple[Forget, frozenset[tuple[str, str]]]
"""(a journal forget, the (session id, request id) of its user's Adds replayed before it)."""


def earlier_adds(entries: tuple[ReplayEntry, ...]) -> dict[int, frozenset[tuple[str, str]]]:
    """By replay position, each forget's user's Adds that the old store took at or before it
    (those ``in_time_order`` places before it), as (session id, request id): the Evidence it
    is forgotten over (``AgentStore.forget_earlier``). ``entries`` are in replay order."""
    before: dict[str, set[tuple[str, str]]] = {}
    found: dict[int, frozenset[tuple[str, str]]] = {}
    for index, entry in enumerate(entries):
        if isinstance(entry, Forget):
            found[index] = frozenset(before.get(entry.user_id, ()))
        else:
            before.setdefault(entry.user_id, set()).add((entry.session_id, entry.request_id))
    return found


def safety_pass(entries: tuple[ReplayEntry, ...]) -> tuple[Safety, ...]:
    """The forgets the safety pass replays once more after every Add, in replay order.

    Each comes with the Adds of its user that the old store took at or before it
    (`earlier_adds`): the Evidence it is forgotten over again
    (``AgentStore.forget_earlier``). ``entries`` are in replay order.
    """
    sources = earlier_adds(entries)
    return tuple((cast(Forget, entries[index]), found) for index, found in sources.items())


def _open(
    journal: Journal, keys: KeySource, target: Path | None = None,
) -> tuple[ReplayEntry, ...]:
    """The journal's records with its forgets opened, in time order (``in_time_order``), by
    `_journal_key`."""
    return in_time_order(journal.open(
        _journal_key(journal, keys, target) if journal.sealed else None))


def _journal_key(journal: Journal, keys: KeySource, target: Path | None) -> JournalKey:
    """The key the journal and its photos file are sealed under; for the copy in ``target`` a
    rebuild's own first."""
    local = None if target is None else _rebuild_dir(target) / "journal.key"
    if local is not None and (local.exists() or local.is_symlink()):
        keys = KeySource(key_file=local)
    return key_for(journal.header.encryption, keys)


def photo_adopter(journal: Journal, keys: KeySource, target: Path, entries: tuple[ReplayEntry, ...],
                  ) -> Callable[[AgentStore], dict[str, int]] | None:
    """Attaches the journal's photos (``agent.photo_transfer``) to matching subjects
    and memories in the rebuilt store (``SubjectPhotos.adopt``); None without a photos file. A
    photos file written with another journal, or changed, brings no photo."""
    sidecar = sidecar_path(_rebuild_dir(target) / "journal.jsonl")
    if not sidecar.is_file():
        return None
    try:
        key = _journal_key(journal, keys, target)
    except QuoteMemError as error:
        notice({"status": "photos_skipped", "code": error.code,
                "message": "The photos file is sealed under the journal's key; name it to "
                           "bring the photos"})
        return None

    def adopt(store: AgentStore) -> dict[str, int]:
        merges = store.replayed_merges(
            entry for entry in entries if isinstance(entry, JournalAddV1))
        photos = SubjectPhotos(target / PHOTOS_FILE, lambda: store_key(target / "workspace"))
        try:
            return photos.adopt(read_sidecar(sidecar, key, journal.sha256), store, merges=merges)
        except QuoteMemError as error:
            notice({"status": "photos_skipped", "code": error.code,
                    "message": "The photos file does not belong to this journal"})
            return {"attached": 0, "unmatched": 0}
        finally:
            photos.close()

    return adopt


def _same_place(first: Path, second: Path) -> bool:
    one, two = first.expanduser().resolve(), second.expanduser().resolve()
    return one == two or one in two.parents or two in one.parents


def made_with(options: RebuildOptions, environment: Mapping[str, str],
              journal: JournalStoreV1 | None = None) -> ProviderConfig:
    """What the new store is made with, checked before anything is created. A flag counts
    first, for the review also ``QUOTEMEM_REVIEW``; what neither names is as in the old store.
    A ``journal`` says its vector size and Add mode, not its review.

    Raises:
        QuoteMemError: ``schema_invalid`` for a value a setting does not have and for a
            review the Add mode cannot take; ``workspace_binding_mismatch`` for a folder that
            is no agent store.
    """
    # Every setting is read: a wrong one would stop the new folder's service once it is made.
    review = cast(ReviewMode | None,
                  read_start({"review": options.review}, environment).get("review"))
    old = (None if journal is not None
           else stored_provider_config(options.source.expanduser() / "workspace"))
    if old is not None:
        dimensions, mode = old.embedding_dimensions, old.add_mode or DEFAULT_ADD_MODE
        if review is None and options.add_mode in (None, mode):
            review = old.review_mode
    else:
        dimensions = None if journal is None else journal.embedding_dimensions
        mode = None if journal is None else cast(AddMode | None, journal.add_mode)
    return agent_provider_config(dimensions=options.dimensions or dimensions or 1024,
                                 add_mode=options.add_mode or mode, review=review)


def _same_words(options: RebuildOptions, made: RebuildMadeV1) -> None:
    """Refuse a flag that says something else than the rebuild that goes on began with.

    Raises:
        QuoteMemError: ``operation_conflict`` naming the flag.
    """
    for flag, named, was in (
            ("--privacy-data", options.privacy_data, made.privacy_data),
            ("--review", options.review, made.review),
            ("--add-mode", options.add_mode, made.add_mode),
            ("--embedding-dimensions", options.dimensions, made.dimensions)):
        if named not in (None, was):
            raise QuoteMemError(
                "operation_conflict", f"--to holds an unfinished rebuild that began "
                f"{f'without {flag}' if was is None else f'with {flag} {was}'}. Leave the flag "
                "out to go on with it, or start again with a new --to")


def _is_of(source: Path, state: RebuildStateV1) -> bool:
    """Whether the rebuild in ``state`` is one of the folder or the journal ``source``. One that
    is not there any more cannot be asked, and a rebuild needs it no more."""
    if source.is_dir():
        check_stopped_store(source)
        refuse_unfinished(source)
        return state.made.source_store is not None and (
            stored_identity(source / "workspace") == state.made.source_store)
    return not source.exists() or read_journal(source).sha256 == state.journal_sha256


def _used_since(source: Path, made: RebuildMadeV1) -> bool:
    """Whether the old folder was told something after its export, or a service uses it now, so
    nobody can say."""
    if made.source_seq is None or not source.is_dir():
        return False
    try:
        return store_change_seq(source) != made.source_seq
    except QuoteMemError:
        return True


def _going_on(source: Path, state: RebuildStateV1) -> RebuildStateV1:
    """The state of a rebuild that goes on, whose plan names what the old folder was told since.
    One that has sent nothing yet is refused then: another one costs nothing more.

    Raises:
        QuoteMemError: ``operation_conflict``.
    """
    left = state.made.not_carried_over
    if TOLD_SINCE in left or not _used_since(source, state.made):
        return state
    if state.next == 0:
        raise QuoteMemError(
            "operation_conflict", "The old folder was used after this rebuild was planned, or a "
            "service uses it now. Stop the service, then start again with a new --to")
    return state.model_copy(update={"made": state.made.model_copy(update={
        "not_carried_over": [*left, TOLD_SINCE]})})


def _privacy_words(options: RebuildOptions, now: Value, *, held: bool, kept: bool) -> GoesAlong:
    """What the plan says of the privacy data the old folder kept.

    Args:
        options: The rebuild options.
        now: The privacy setting of the new folder.
        held: Whether the old folder holds something from a Keep.
        kept: Whether an Add that is sent again was kept as written.
    """
    if not (held or kept):
        return GoesAlong()
    if options.removes:
        return GoesAlong(left=[
            "Privacy data that was kept, as --privacy-data off says: a mark stands in its place. "
            "The old folder, its exports and its cloud copies hold it until you delete them."])
    if options.source.expanduser().is_file() and held and not kept:
        return GoesAlong(left=["Privacy data that was kept. The journal was exported while the "
                               "setting was off."])
    return GoesAlong(["Privacy data that was kept: carried over and shown."
                      if now.value == KEEP else
                      "Kept earlier and hidden now: carried over, still hidden."])


def _copy_beside(source: Path, path: Path) -> None:
    """Copy ``source`` to the private file ``path``, which appears once it is whole."""
    staged = path.with_name(path.name + ".tmp")
    staged.unlink(missing_ok=True)
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "wb") as stream, source.open("rb") as original:
        shutil.copyfileobj(original, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staged, path)


def prepare(
    options: RebuildOptions, environment: Mapping[str, str], keys: KeySource | None = None,
    *, owners: ExitStack | None = None,
) -> tuple[Journal, tuple[ReplayEntry, ...], RebuildStateV1]:
    """Start or resume a rebuild: the verified journal, its opened records and the state. A
    new one takes the settings and the main user of the old folder into the new one.

    Args:
        options: The rebuild options.
        environment: What a start of the service would read, for what no flag names.
        keys: Where the key of a journal file is (not needed for a data directory,
            whose export the rebuild seals under its own key).

    Raises:
        QuoteMemError: ``operation_conflict`` when the target holds anything but this
            rebuild, or names the source, or when a flag says something else than the
            unfinished rebuild began with, or its plan is older than the old folder's last
            change (`_going_on`); ``input_required`` or ``secret_rejected``
            when a journal's forgets cannot be opened; ``schema_invalid`` for a journal
            and ``schema_mismatch`` for a store of another release, before anything is
            written; the export's and journal's refusals, and those of `made_with`.
    """
    from quotemem.agent.demo_control import check_folder, lifecycle

    def admit(demo: bool) -> None:
        if demo and owners is not None:
            owners.enter_context(lifecycle(target, environment))
        else:
            check_folder(target, demo=demo, environment=environment)

    keys = keys or KeySource()
    source, target = options.source.expanduser(), options.target.expanduser()
    if _same_place(source, target):
        raise QuoteMemError("operation_conflict", "--to must be a new directory outside --from")
    state = _target_state(target) if target.is_dir() else None
    journal_path = _rebuild_dir(target) / "journal.jsonl"
    if state is not None:
        admit(state.made.demo)
        if not _is_of(source, state):
            raise QuoteMemError("operation_conflict", "--to holds the rebuild of another folder "
                                "or journal than --from. Name a new directory")
        if state.complete:
            raise QuoteMemError(
                "operation_conflict", f"This rebuild has already completed. {_serve_hint(state)}")
        journal = read_journal(journal_path)
        require_release(journal.header)
        if journal.sha256 != state.journal_sha256 or state.made.demo != journal.header.store.demo:
            raise QuoteMemError("parity_mismatch", "The rebuild's journal copy changed")
        _same_words(options, state.made)
        return journal, _open(journal, keys, target), _going_on(source, state)
    if target.exists() and not target.is_dir():
        raise QuoteMemError("operation_conflict", "--to is a file. Name a new directory")
    left, other = _found_in(target)
    if other is not None:
        raise QuoteMemError(
            "operation_conflict", f"--to is not empty: {other} is there. A rebuild never "
            "overwrites a store. Name a new directory")
    folder = None if source.is_file() else source
    copied: Journal | None = None
    opened: tuple[ReplayEntry, ...] | None = None
    exported: ExportResult | None = None
    if folder is None:
        # Refuse a journal of another release, or whose forgets cannot be opened, before
        # creating anything.
        copied = read_journal(source)
        require_release(copied.header)
        opened = _open(copied, keys)
        demo = copied.header.store.demo
    else:
        from quotemem.agent.demo_control import installation

        require_exportable(folder)
        refuse_unfinished(folder)
        demo = installation(folder) is not None
    admit(demo)
    if demo:
        from quotemem.store.sample_vectors import DIMENSIONS

        environment = {}
        if options.dimensions not in (None, DIMENSIONS):
            raise QuoteMemError("binding_mismatch", "The demo uses its local embedding model")
    config = made_with(options, environment, None if copied is None else copied.header.store)
    main_user = None if folder is None else saved_main_user(folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    ensure_private_directory(target)
    ensure_private_directory(_rebuild_dir(target))
    os.close(open_private_file(_preparing(target), os.O_CREAT | os.O_WRONLY))
    for path in left:
        if path != _preparing(target):
            path.unlink()
    if folder is None:
        _copy_beside(source, journal_path)
        if (photos := sidecar_path(source)).is_file():
            # The photos the export wrote beside the journal, sealed under its key.
            _copy_beside(photos, sidecar_path(journal_path))
    else:
        key = JournalKey.generate()
        write_key_file(_rebuild_dir(target) / "journal.key", key)
        # All the old folder kept, also what it hides now, unless the user leaves it out.
        exported = export_store(folder, journal_path, key=key, temporary=True,
                                position=OFF if options.removes else KEEP)
        notice({"status": "exported", "skipped": asdict(exported.skips)})
    journal = read_journal(journal_path)
    if demo != journal.header.store.demo or (copied and copied.sha256 != journal.sha256):
        raise QuoteMemError("parity_mismatch", "The journal changed while it was copied")
    if opened is None:
        opened = _open(journal, keys, target)
    kept = any(entry.privacy_data == KEEP for entry in opened
               if isinstance(entry, JournalAddV1))
    now = carry(folder, target, {PRIVACY_DATA: options.privacy_data}, environment,
                holds=kept and not options.removes)
    if main_user is not None:
        kept_main_user(target, main_user)
    said = goes_along(
        opened, _privacy_words(options, now[PRIVACY_DATA], kept=kept,
                               held=journal.header.kept_secrets is True),
        folder=folder, exported=exported, photos=sidecar_path(journal_path).is_file(),
        main_user=main_user is not None)
    at = _now_ms()
    state = RebuildStateV1(
        journal_sha256=journal.sha256, total=len(journal.entries), next=0,
        started_at_ms=at, updated_at_ms=at, made=RebuildMadeV1(
            demo=demo, dimensions=config.embedding_dimensions,
            add_mode=config.add_mode or DEFAULT_ADD_MODE,
            review=config.review_mode, privacy_data=options.privacy_data,
            carried_over=said.carried, not_carried_over=said.left,
            source_seq=None if exported is None else exported.change_seq,
            source_store=None if folder is None else stored_identity(folder / "workspace")),
    )
    _write_state(target, state)
    _preparing(target).unlink()
    return journal, opened, state


def plan(journal: Journal, state: RebuildStateV1,
         texts: Callable[[Sequence[str]], Mapping[str, str] | None] = lambda _: None, *,
         settings: Sequence[str] = ()) -> RebuildPlan:
    """The rebuild plan of ``journal`` from ``state``. ``texts`` reads what the old store shows
    of the memories at risk; ``settings`` says those of the new folder."""
    counts = journal.end.counts
    finished = [e for e in journal.entries if isinstance(e, JournalAddV1) and e.finished]
    removed = tuple(sorted({
        memory.memory_id for entry in journal.entries if isinstance(entry, JournalAddV1)
        for memory in entry.source_removed}))
    return RebuildPlan(
        adds=counts.adds, forget_statements=counts.forget_statements,
        messages=counts.messages, content_bytes=counts.content_bytes,
        resume_at=state.next, total=state.total, made=state.made, settings=tuple(settings),
        finished=len(finished),
        finished_bytes=sum(len(m.content.encode()) for e in finished for m in e.messages),
        source_removed=removed, texts=texts(removed) if removed else None,
    )


def _old_texts(options: RebuildOptions, position: str,
               memory_ids: Sequence[str]) -> Mapping[str, str] | None:
    """What the old data folder's listing shows of these memories with the privacy setting in
    ``position``, the new folder's; None when ``--from`` is a journal or the folder cannot be
    read now."""
    source = options.source.expanduser()
    if not source.is_dir():
        return None
    try:
        return listed_texts(source, memory_ids, position)
    except QuoteMemError:
        return None


def kept_values(entries: tuple[ReplayEntry, ...]) -> SecretMatcher:
    """A matcher of every secret the journal's Adds say with a recognized label (across
    messages, as the service registers them), under a key made for this rebuild only, so
    the same value said elsewhere without its label is found too (`add_body`)."""
    key = ValueKey(os.urandom(32))
    digests: dict[str, bool] = {}
    for entry in entries:
        if not isinstance(entry, JournalAddV1):
            continue
        contents = [message.content for message in entry.messages]
        for text, spans in zip(contents, secret_spans_across(contents), strict=True):
            for _, value in span_values(text, spans):
                digests[key.digest(value)] = is_short(value)
    return SecretMatcher(key, digests)


def _said_at(message: JournalMessageV1) -> int | None:
    """When a replayed message was said. A store can hold a number that no date can show, which
    an Add no longer takes: that is no time, so its message is replayed without one."""
    at = message.timestamp
    return at if at is not None and in_calendar(at, message.utc_offset_minutes) else None


def add_body(entry: JournalAddV1, *, hide: SecretMatcher | None = None) -> dict[str, object]:
    """The ``/memory/add`` body that replays one journal Add; with ``hide`` (`kept_values`)
    every secret it finds, across the messages, is ``[redacted credential]``."""
    messages: list[dict[str, object]] = []
    versioned = entry.source_metadata_version is not None
    contents = _replay_contents(entry, hide)
    for message, content in zip(entry.messages, contents, strict=True):
        fields: dict[str, object] = {"role": message.role, "content": content}
        if message.undated_import:
            fields["undated_import"] = True
        if message.attributed:
            fields["attributed"] = True
        if (at := _said_at(message)) is not None:
            fields["timestamp"] = at
            if message.utc_offset_minutes is not None:
                fields["utc_offset_minutes"] = message.utc_offset_minutes
        if message.speaker is not None:
            fields["speaker"] = message.speaker
            versioned = True
        if message.source_participant is not None:
            fields["source_participant"] = message.source_participant
            versioned = True
        messages.append(fields)
    body: dict[str, object] = {
        "user_id": entry.user_id, "session_id": entry.session_id,
        "request_id": entry.request_id, "messages": messages,
    }
    if any(message.role == MESSAGE_ROLE_TOOL for message in entry.messages):
        body["include_tool_output"] = True
    if versioned:
        body["source_metadata_version"] = 1
    if entry.unattended:
        body["unattended"] = True
    return body


class RebuildStopped(QuoteMemError):
    """A record could not be sent; the rebuild resumes at it when run again."""


def _retry_seconds(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("retry-after", "")
    try:
        seconds = float(header)
    except ValueError:
        seconds = float(2 ** attempt)
    return min(max(seconds, 0.5), _MAX_RETRY_SECONDS)


def _code(response: httpx.Response) -> str:
    try:
        value: object = response.json()
    except ValueError:
        return f"http_{response.status_code}"
    if isinstance(value, dict):
        code = cast(dict[str, Any], value).get("code")
        if isinstance(code, str):
            return code
    return f"http_{response.status_code}"


async def _post(
    http: httpx.AsyncClient, path: str, body: Mapping[str, object], *, record: int,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> dict[str, Any]:
    """POST with retries for transient refusals; the JSON answer.

    The records after an Add act on its memories, so an answer whose messages wait to be read
    again (``agent.waiting``) is asked for again too, and stops the rebuild in the end: the
    new store reads them at its next start, when the rebuild is run again.
    """
    for attempt in range(RETRY_ATTEMPTS):
        try:
            response = await http.post(path, json=body)
        except httpx.TransportError:
            if attempt + 1 == RETRY_ATTEMPTS:
                raise RebuildStopped(
                    "provider_unavailable", f"Record {record} could not be sent; run again",
                ) from None
            await sleep(min(2.0 ** attempt, _MAX_RETRY_SECONDS))
            continue
        if response.status_code == 200:
            answer = cast(dict[str, Any], response.json())
            report = cast(dict[str, Any], answer.get("agent") or {})
            waiting = cast(dict[str, Any] | None, report.get("waiting"))
            if waiting is None:
                return answer
            if attempt + 1 == RETRY_ATTEMPTS:
                raise RebuildStopped("provider_unavailable",
                                     f"Record {record}: {waiting['line']} Run again.")
            await sleep(_retry_seconds(response, attempt))
            continue
        if response.status_code not in _RETRYABLE_STATUS or attempt + 1 == RETRY_ATTEMPTS:
            code = _code(response)
            raise RebuildStopped(
                code, f"Record {record} was refused ({code}); fix the cause and run again",
            )
        await sleep(_retry_seconds(response, attempt))
    raise RebuildStopped("delivery_busy", f"Record {record} was not accepted; run again")


@dataclass
class _Forgotten:
    """What the replayed forgets did: memories forgotten, and statements tombstoned over
    the user's withheld markers (those of a user whose Evidence held any)."""

    memories: int = 0
    tombstoned: int = 0


async def _forget(
    store: AgentStore, entry: Forget, *, record: int, sources: frozenset[tuple[str, str]],
    markers: frozenset[QuotedRange], keep: frozenset[str],
) -> _Forgotten:
    """Forget each statement of one journal forget at its place in time; what that did.

    No statement and no value of it is sent to a provider. Each statement is first
    tombstoned over the user's withheld markers (``AgentStore.forget_withheld``), with the
    old store's vectors of it when they are in this store's space (``Forget.carried``): the
    old store's forget withheld its words, so the replay holds the marker where they were,
    and every journal statement is one of the old store's tombstones. It is then forgotten
    over the Evidence of ``sources``, the user's Adds replayed before it
    (``AgentStore.forget_earlier``: found by the tombstone's vector and by words, picked
    with the value hidden), sparing ``keep``, the memories the old store held when it was
    exported (``AgentStore.held_memories``), and tombstoned over the markers again, so a
    marker the forget left readable is no ``[withheld]`` hit. What the old store never held
    beside withheld words (``partly``, ``held``) is left to the safety pass: the journal's
    withheld ranges are the old store's at export, from every forget, not from this one, so
    taking those memories here would end, before the Adds between this forget and a later
    one, memories the old store still held then. What it writes stands at the time the old
    store admitted it (``replay_at``), among the receipts of the messages around it.

    Raises:
        RebuildStopped: When a forget did not complete (a provider that did not answer the
            pick, a forget a concurrent change refused); the rebuild resumes at it.
    """
    done_by = _Forgotten()
    try:
        for statement, vectors in zip(entry.statements, entry.carried(), strict=True):
            await asyncio.to_thread(partial(
                store.forget_withheld, entry.user_id, statement, markers=markers,
                vectors=vectors, replay_at=entry.at_ms))
            done_by.memories += await asyncio.to_thread(partial(
                store.forget_earlier, entry.user_id, statement, sources, keep=keep,
                replay_at=entry.at_ms))
            if await asyncio.to_thread(partial(
                    store.forget_withheld, entry.user_id, statement, markers=markers,
                    vectors=vectors, replay_at=entry.at_ms)):
                done_by.tombstoned += 1
    except RebuildStopped:
        raise
    except QuoteMemError as error:
        raise RebuildStopped(
            error.code, f"Record {record}'s forget did not complete ({error.code}); run again",
        ) from error
    return done_by


type Progress = Callable[[int, RebuildStateV1], None]


type Retirement = tuple[str, Literal["update", "correct", "retract"], QuotedRange, EndedV1 | None]
"""(user id, the relation that ended the memory, its quoted range in the new store, the end its
old row recorded)."""


def retirements(entries: tuple[ReplayEntry, ...]) -> dict[int, list[Retirement]]:
    """The journal's ``retired`` words, by the record after which each memory ends.

    A replayed message's position in its Add is its ordinal in the new store.

    Raises:
        QuoteMemError: ``schema_invalid`` when a range names no Add of its user at or
            after the Add that quotes it.
    """
    places: dict[tuple[str, str, str], int] = {
        (entry.user_id, entry.session_id, entry.request_id): index
        for index, entry in enumerate(entries) if isinstance(entry, JournalAddV1)
    }
    found: dict[int, list[Retirement]] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, JournalAddV1):
            continue
        for span in entry.retired:
            after = places.get((entry.user_id, span.after.session_id, span.after.request_id))
            if after is None or after < index:
                raise QuoteMemError("schema_invalid",
                               f"Record {index} names a retirement point that is not a later Add")
            found.setdefault(after, []).append((entry.user_id, span.ended, QuotedRange(
                entry.session_id, entry.request_id, span.message, span.byte_start,
                span.byte_end,
            ), span.end_at))
    return found


def _retire(service: AgentService, retiring: list[Retirement]) -> int:
    """End the memories of the new store that quote ``retiring``; how many this ended."""
    grouped: dict[tuple[str, Literal["update", "correct", "retract"], str],
                  tuple[EndedV1 | None, list[QuotedRange]]] = {}
    for user_id, relation, quoted, end_at in retiring:
        key = user_id, relation, "" if end_at is None else end_at.model_dump_json()
        grouped.setdefault(key, (end_at, []))[1].append(quoted)
    return sum(service.store.retire(user_id, ranges, relation, end_at)
               for (user_id, relation, _), (end_at, ranges) in sorted(
                   grouped.items(), key=lambda entry: entry[0]))


def _restore_finished(store: AgentStore, entries: tuple[ReplayEntry, ...],
                      hide: SecretMatcher | None) -> None:
    """Restore only the finished rows still covered by the journal's exact visible words."""
    from quotemem.store.finished import load_sample

    data = load_sample()
    records = {m.item.object_id: m for m in data.memories}
    selected: set[str] = set()
    for entry in entries:
        if not isinstance(entry, JournalAddV1) or not isinstance(entry.finished, JournalFinishedV1):
            continue
        finished = entry.finished
        row = records.get(finished.local_id)
        if (not row or finished.local_id in selected or not entry.supports(row)
                or finished != JournalFinishedV1.capture(row)
                or _replay_contents(entry, hide) != [entry.messages[0].content]):
            raise QuoteMemError("parity_mismatch", "The sample journal message does not match")
        selected.add(finished.local_id)
    store.load_sample(data, selected=frozenset(selected))


async def replay(
    service: AgentService, client: httpx.Client, entries: tuple[ReplayEntry, ...],
    state: RebuildStateV1,
    *, async_transport: httpx.AsyncBaseTransport | None = None,
    progress: Progress | None = None, hide: SecretMatcher | None = None,
    photos: Callable[[AgentStore], dict[str, int]] | None = None,
) -> RebuildStateV1:
    """Send the journal's opened records from ``state.next`` to a runtime over ``service``.

    ``entries`` are in replay order (``in_time_order``); ``state.next`` counts in it.
    A new folder that holds nothing from a Keep gets no value: ``hide`` hides the secrets of
    each Add (`add_body`; the service itself takes out its contacts) and of each forgotten
    statement, whose contacts are hidden here too (``export.hidden_forgets``).
    ``photos`` attaches the journal's photos to the new store once every record and
    the safety pass are done (`photo_adopter`); a resumed rebuild attaches only those whose
    subject has none yet.

    Returns:
        The final state, ``complete`` when every record was sent.
    """
    from quotemem.api.cli import bench_runtime, serving_controller_factory

    if not service.privacy.now().held:
        entries = tuple(hidden_forgets(
            entries, None if hide is None else lambda _user: hide, pii=True))
    ending = retirements(entries)
    rewithholding = late_markers(entries)
    markers = marker_ranges(entries, hide)
    befores = earlier_adds(entries)
    held = held_ranges(entries)
    target = service.options.data_dir
    runtime = bench_runtime(
        service.workspace, service.config, service.core_environment(), job_id=AGENT_JOB_ID,
        credentials=service.credentials,
        search_timeout_seconds=service.options.request_timeout_seconds,
        request_contract_version=DEFAULT_REQUEST_CONTRACT_VERSION, client=client,
        async_client_factory=lambda: RoutedAsyncClient(
            service.routes, transport=async_transport,
        ),
        measurement=None, inspection=None,
        start_settings=service.forget_settings,
        controller_factory=service.store.capturing(serving_controller_factory()),
    )
    try:
        service.state.enter("opening")
        app = service.gateway.serving(runtime.start())
        listener = UvicornListener(app, host="127.0.0.1", port=0)
        runtime.attach_listener(listener)
        await listener.start(time.monotonic() + 30)
        runtime.activate()
        service.store.attach(runtime.lifetime)
        if state.made.demo and state.next == 0:
            await asyncio.to_thread(_restore_finished, service.store, entries, hide)
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{listener.port}", trust_env=False,
            timeout=service.options.request_timeout_seconds + 30,
            headers={"Authorization": f"Bearer {service.credentials.secret}"},
        ) as http:
            privacy = service.gateway.privacy
            forgotten = retired = tombstoned = 0
            while state.next < state.total:
                entry = entries[state.next]
                if isinstance(entry, JournalAddV1):
                    service.gateway.privacy = privacy.replaying(entry.privacy_data)
                    if not entry.finished:
                        with service.store.replaying(entry):
                            prompts = [m for m in entry.messages if m.role != "assistant"]
                            seen = prompts[0].after_write_ms if len(prompts) == 1 else None
                            if seen is not None and 0 < seen <= entry.ingested_at_ms:
                                key = (entry.user_id, entry.session_id, entry.request_id)
                                service.gateway.replayed_note = key, seen
                            try:
                                await _post(http, "/memory/add", add_body(entry, hide=hide),
                                            record=state.next)
                            finally:
                                service.gateway.replayed_note = None
                    alone = frozenset(span.ordinal for span in entry.withheld
                                      if span.reason == FORGOTTEN_MESSAGE)
                    whole = any(span.reason == FORGOTTEN_CONVERSATION for span in entry.withheld)
                    if alone or whole:
                        await asyncio.to_thread(partial(
                            service.store.restore_whole_cuts, entry.user_id, entry.session_id,
                            entry.request_id, alone=alone, conversation=whole))
                    if state.next in ending:
                        retired += await asyncio.to_thread(
                            _retire, service, ending[state.next])
                    for index in range(state.next_person, len(entry.people)):
                        missed = await asyncio.to_thread(
                            service.store.replay_decision, entry, index)
                        if missed is not None:
                            # A later decision can make an earlier mismatch look applicable.
                            state = state.model_copy(update={
                                "next_person": index + 1, "updated_at_ms": _now_ms(),
                                "missed_people": [*state.missed_people, missed]})
                            _write_state(target, state)
                    if state.next in rewithholding:
                        late = rewithholding[state.next]
                        await asyncio.to_thread(partial(
                            service.store.forget_withheld, late.user_id, late.statements[-1],
                            markers=markers.get(late.user_id, frozenset()),
                            enforces=late.at_ms, vectors=late.carried()[-1]))
                else:
                    # What the old store held is spared, as by the safety pass.
                    keep = await asyncio.to_thread(
                        service.store.held_memories, entry.user_id,
                        held.get(entry.user_id, frozenset()))
                    done_by = await _forget(
                        service.store, entry, record=state.next, sources=befores[state.next],
                        markers=markers.get(entry.user_id, frozenset()), keep=keep)
                    forgotten += done_by.memories
                    tombstoned += done_by.tombstoned
                state = state.model_copy(update={
                    "next": state.next + 1, "next_person": 0, "updated_at_ms": _now_ms(),
                })
                _write_state(target, state)
                if progress is not None:
                    progress(state.next, state)
                if state.next == state.total or state.next % 25 == 0:
                    notice({"status": "rebuilding", "done": state.next, "total": state.total,
                            "memories_forgotten": forgotten, "memories_retired": retired,
                            "statements_tombstoned": tombstoned})
            if not state.complete:
                # The safety pass, run again whole by a resumed rebuild (it is idempotent).
                # A repeat adds to what the replay forgot: the forget shadow keeps the stamps
                # the replay gave it, and what it adds takes the forget's own time. What the
                # old store held is read once per user, before the pass forgets anything.
                quoted = held_quotes(held)
                withheld_adds = partly_withheld(entries)
                kept: dict[str, frozenset[str]] = {}
                for forget, sources in safety_pass(entries):
                    if forget.user_id not in kept:
                        kept[forget.user_id] = await asyncio.to_thread(
                            service.store.held_memories, forget.user_id,
                            held.get(forget.user_id, frozenset()))
                    for statement, vectors in zip(forget.statements, forget.carried(),
                                                  strict=True):
                        forgotten += await asyncio.to_thread(partial(
                            service.store.forget_earlier, forget.user_id, statement, sources,
                            enforces=forget.at_ms, keep=kept[forget.user_id],
                            partly=sources & withheld_adds.get(forget.user_id, frozenset()),
                            held=quoted.get(forget.user_id, frozenset())))
                        if await asyncio.to_thread(partial(
                                service.store.forget_withheld, forget.user_id, statement,
                                markers=markers.get(forget.user_id, frozenset()),
                                enforces=forget.at_ms, vectors=vectors)):
                            tombstoned += 1
                notice({"status": "safety_pass", "memories_forgotten": forgotten,
                        "statements_tombstoned": tombstoned})
            if not state.complete and photos is not None:
                adopted = await asyncio.to_thread(photos, service.store)
                dropped = adopted["unmatched"] + adopted.get("attachments_unmatched", 0)
                if dropped:
                    notice({"status": "photos_unmatched", "count": dropped,
                            "message": f"Could not match {dropped} photos to the rebuilt store."})
                notice({"status": "photos_attached", "photos": adopted["attached"],
                        "photos_unmatched": adopted["unmatched"],
                        "attachments_attached": adopted.get("attachments_attached", 0),
                        "attachments_unmatched": adopted.get("attachments_unmatched", 0)})
            if not state.complete:
                state = state.model_copy(update={"complete": True, "updated_at_ms": _now_ms()})
                _write_state(target, state)
    finally:
        deadline = time.monotonic() + DRAIN_SECONDS
        while not (await runtime.drain(min(deadline, time.monotonic() + 2))).complete:
            if time.monotonic() >= deadline:
                raise QuoteMemError("service_unhealthy", "The new store did not drain")
        while not await runtime.close_async(min(deadline, time.monotonic() + 2)):
            if time.monotonic() >= deadline:
                raise QuoteMemError("service_unhealthy", "The new store did not close")
    return state


def _demo_chat(entries: tuple[ReplayEntry, ...]) -> dict[str, str] | None:
    """Only messages added by the visitor need a chat model."""
    from quotemem.agent.demo_control import typed_chat

    count = sum(len(e.messages) for e in entries if isinstance(e, JournalAddV1) and not e.finished)
    if not count:
        return None
    required = "Rebuilding added demo messages needs an interactive terminal and a chat model."
    terminal = stream(error=True)
    if not sys.stdin or not sys.stdin.isatty() or not terminal or not terminal.isatty():
        raise QuoteMemError("input_required", required)
    messages = "message" if count == 1 else "messages"
    try:
        if not say(
            f"Rebuilding sends {count} extra chat {messages} to "
            "the chat service you name next and may incur charges. "
            "It also downloads about 665 MB for local search if needed. Continue? [y/N]",
            error=True):
            raise QuoteMemError("input_required", required)
        if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
            raise QuoteMemError("input_required", "Rebuild cancelled. No messages were sent.")
        given: dict[str, str] = {}
        for part, question in (
            ("chat_base_url", "Address of any service that speaks the OpenAI API, up to /v1:"),
            ("chat_model", "Model name:"),
        ):
            if not say(question, error=True):
                raise QuoteMemError("input_required", required)
            given[part] = sys.stdin.readline()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            given["chat_api_key"] = getpass.getpass("API key for this rebuild only: ",
                                                    stream=terminal)
    except (EOFError, OSError, getpass.GetPassWarning):
        raise QuoteMemError("input_required", required) from None
    return typed_chat(given)


def run_rebuild(
    options: RebuildOptions, environment: Mapping[str, str], *,
    keys: KeySource | None = None,
    transport: httpx.BaseTransport | None = None,
    async_transport: httpx.AsyncBaseTransport | None = None,
    progress: Progress | None = None,
) -> int:
    """Run one rebuild; the process exit code.

    Args:
        options: The rebuild options.
        environment: Provider and token variables, as for ``quotemem serve``.
        keys: Where a journal file's key is.
        transport: A provider transport replacing the network (tests).
        async_transport: Its asynchronous counterpart.
        progress: Called after each record (tests).
    """
    with ExitStack() as owners:
        return _run_rebuild(options, environment, keys, transport, async_transport,
                            progress, owners)


def _run_rebuild(
    options: RebuildOptions, environment: Mapping[str, str], keys: KeySource | None,
    transport: httpx.BaseTransport | None, async_transport: httpx.AsyncBaseTransport | None,
    progress: Progress | None, owners: ExitStack,
) -> int:
    source, target = options.source.expanduser(), options.target.expanduser()
    ended = _target_state(target) if target.is_dir() and not options.dry_run else None
    if ended is not None and ended.complete and _is_of(source, ended) and _copy(target):
        from quotemem.agent.demo_control import check_folder, lifecycle

        # It ended after its last record and before it could say so.
        if ended.made.demo:
            owners.enter_context(lifecycle(target, environment))
        else:
            check_folder(target, demo=False)
        drop_copy(target)
        return _rebuilt(options, ended)
    journal, entries, state = prepare(options, environment, keys, owners=owners)
    if state.made.demo:
        environment = {}
    # The new folder alone says what becomes of privacy data, also when a rebuild goes on: no
    # flag and no variable does. The models and the caps are those a start would have now.
    others = {name: value for name, value in environment.items()
              if name not in TABLE[PRIVACY_DATA].variables}
    settings = Settings.open({}, others, target, stopped=True, only=SWITCHES)
    now = settings.now()
    notice(plan(journal, state, partial(_old_texts, options, now[PRIVACY_DATA].value),
                settings=now.lines()).estimate())
    if options.dry_run:
        notice({"status": "dry_run", "resume_with": "the same command without --dry-run"})
        return 0
    demo = state.made.demo
    chat = _demo_chat(entries) if demo else None
    opening = AgentServeOptions(
        data_dir=target, port=0, dimensions=state.made.dimensions,
        add_mode=state.made.add_mode, review=state.made.review,
        request_timeout_seconds=options.request_timeout_seconds,
    )
    try:
        if demo:
            from quotemem.agent.sample import create_demo

            service = create_demo(target, settings=settings, owned=True, options=opening)
        else:
            service = compose(opening, environment, settings)
    except QuoteMemError as error:
        if error.code != "workspace_locked":
            raise
        # compose names serve's --data-dir; the rebuild's store is its --to directory.
        raise QuoteMemError("workspace_locked", TARGET_IN_USE) from None
    with ExitStack() as cleanup:
        gateway = service.gateway
        if demo:
            from quotemem.agent.demo_control import DemoControl

            assert gateway.console is not None and isinstance(gateway.console.demo, DemoControl)
            control = gateway.console.demo
            cleanup.callback(control.close)
            cleanup.callback(service.close_files)
            if chat is not None:
                if why := control.connect(chat):
                    raise QuoteMemError(
                        "provider_unavailable",
                        f"The chat service refused ({why}). Check the address, model and key")
                assert control.local is not None
                control.local.prepare()
            if gateway.sources is not None:
                cleanup.callback(gateway.sources.close)
            if gateway.photos is not None:
                cleanup.callback(gateway.photos.close)
        # Replay records no client or memory source and has no console.
        gateway.console = None
        gateway.sources = None
        gateway.photos = None
        if gateway.utterances is not None:
            gateway.utterances.replaying = True
        client = cleanup.enter_context(RoutedClient(service.routes, transport=transport))
        probed = (probe_embedding if demo else probe_providers)(client, service.routes)
        service.state.probed(probed)
        if not probed.ok:
            raise QuoteMemError(
                "provider_unavailable",
                f"The {probed.part} provider is unavailable ({probed.code}): "
                f"{probed.hint or 'check its configuration'}; run again to resume",
            )
        final = asyncio.run(replay(
            service, client, entries, state, async_transport=async_transport,
            progress=progress,
            photos=photo_adopter(journal, keys or KeySource(), target, entries),
            hide=kept_values(entries) if journal.header.kept_secrets
            and not now[PRIVACY_DATA].held else None))
    drop_copy(target)
    return _rebuilt(options, final)


def _unmatched(folder: Path, state: RebuildStateV1,
               listing: Callable[[str], MemoryListV1]) -> list[dict[str, str]]:
    users = rebuilt_users(folder)
    decisions: list[dict[str, str]] = []
    for scope in dict.fromkeys(m.scope_id for m in state.missed_people):
        user = users.get(scope)
        shown = listing(user) if user else None
        decisions.extend(m.describe(shown) for m in state.missed_people if m.scope_id == scope)
    return decisions


def missed_people(folder: Path, url: str, environment: Mapping[str, str]) -> None:
    """Report the last rebuild's unmatched decisions with current names in every dataset."""
    from quotemem.agent.memories import list_memories

    check_stopped_store(folder)
    state = _checkpoint(folder)
    if isinstance(state, RebuildStateV1) and state.missed_people:
        decisions = _unmatched(folder, state, lambda user: list_memories(
            folder, url=url, user_id=user, status="all", limit=None, environment=environment)[0])
        notice({"people_unmatched": len(decisions), "decisions": decisions})


def _serve_hint(state: RebuildStateV1) -> str:
    command = "sample" if state.made.demo else "serve"
    return f"Serve it with: quotemem {command} --data-dir <the --to directory>"


def _rebuilt(options: RebuildOptions, state: RebuildStateV1) -> int:
    from quotemem.agent.memories import as_served, collect, read_offline
    from quotemem.agent.privacy import Privacy

    target = options.target.expanduser()
    mistakes: list[dict[str, str]] = []
    if state.missed_people:
        rules = Privacy.of_folder(target)
        with read_offline(target) as page:
            mistakes = _unmatched(target, state, lambda user: as_served(
                collect(page, user_id=user, status="all", limit=None), rules, user))
    notice({"status": "rebuilt", "records": state.total,
            **({"people_unmatched": len(mistakes), "decisions": mistakes} if mistakes else {}),
            "data_dir": str(options.target.expanduser()),
            **({"not_carried_over": [TOLD_SINCE]}
               if _used_since(options.source.expanduser(), state.made) else {}),
            "next": _serve_hint(state)})
    return 0


TARGET_IN_USE = ("Another QuoteMem process is using the --to directory; stop it, or "
                 "rebuild into another --to directory")
"""Why a rebuild whose new store another process holds stops before anything is written."""


def _with_this_release() -> str:
    """The rebuild of a store this release refuses, and that this release runs it: an earlier
    one hides the privacy data the old folder kept unless a flag says otherwise."""
    return (f"with this release, QuoteMem {running_release()}: `quotemem rebuild --from <this "
            "data dir> --to <new data dir>`. An earlier release may leave out the privacy data "
            "you kept.")


def describe_upgrade(code: str) -> dict[str, object] | None:
    """The fix-it hint for a store this release cannot open, else None."""
    if code == "schema_mismatch":
        return {"upgrade": OtherRelease.message}
    if code == "workspace_moved":
        return {
            "upgrade": "To make a separate store, rebuild into an empty folder "
                       f"{_with_this_release()} This uses your models.",
        }
    if code == "workspace_binding_mismatch":
        return {
            "upgrade": "This store uses different settings, such as its embedding model or "
                       "review. Rebuild it from its own evidence into a new directory "
                       f"{_with_this_release()} `quotemem export --data-dir <this data dir> "
                       "--out <file>` writes a backup journal first.",
        }
    return None
