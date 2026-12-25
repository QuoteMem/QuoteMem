"""The one owner of what the privacy-data switch does.

Privacy data is the passwords, keys, tokens, ID and card numbers (secrets, ``agent.secrets``)
and the email addresses and phone numbers (contacts, ``agent.pii``) a user writes. The switch
(``core.settings``, `PRIVACY_DATA`) has two positions:

- ``off`` (the default): nothing recognized is stored, and nothing kept earlier is shown.
- ``keep``: both are stored as written, found by Search and shown.

Every step that meets a text asks here, and no other module reads the position:

1. *Arriving*: what may be stored of it? The position when the request arrived decides
   (`Rules.arriving` for an Add, `Rules.asked` for a Search's question, `Rules.stated` for a
   forget's statement). What an Add keeps is registered before the store gets it
   (`Rules.register`), or the Add is refused. The store keeps the position with the Add
   (`Rules.position`), so nothing asks for it again: not a retry, a restart or a rebuild.
2. *Leaving*: what may be shown of it? The position when the answer leaves decides
   (`Rules.leaving`, read by ``agent.privacy_projection``).
3. *To a model provider*: what may it see? Never a recognized value, in either position
   (`Privacy.provider`; contacts by ``agent.pii.Scrubbing``).
4. *The record of a Search*: never a recognized value, in either position
   (`Privacy.recorded`).
5. *Left by a forget*: what may its tombstone say of the person's words? With Off no value
   (`Privacy.left_marks`).
6. *Sent again*: is it an Add the store holds? Then the position it first arrived under decides,
   whatever the switch says now (`Rules.again`), and the words the store holds it in: those of
   an earlier release that recognized fewer values, those with the values that its sender takes
   out since, or those it came with where its values were removed for good since. Is it a
   message another request delivered? One form of its words tells it in either position
   (`fixed_form`, `Rules.one_form`).
7. *Removed for good*: may what a Keep left be taken out of the store? With Off alone
   (`Rules.removes_kept`); then the folder holds nothing from a Keep (`Privacy.let_go`).

`Privacy.now` is one frozen `Rules`: a request takes it once when it arrives and its answer
once when it leaves, so a change in between never mixes the two positions in one text.

One fact about the folder counts beside the position: whether it holds something from a Keep
(``held``). Where nothing was ever kept no value is registered, and an answer is read for
contacts alone.

`_hide` is the one place that recognizes and takes out what a text may not keep.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Final, NamedTuple, Protocol

from quotemem.agent.pii import contact_key, redact_pii
from quotemem.agent.privacy_projection import PII_ONLY, Matchers, PrivacySnapshot
from quotemem.agent.secret_registry import KeptSecrets, marked_values, recorded_matchers
from quotemem.agent.secrets import (
    KEPT,
    REDACTION,
    SECRETS_HEADER,
    Registered,
    SecretMatcher,
    mask_across,
    registrations,
    replaced,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.forgotten_values import PORT_MARKER, Mark, marked
from quotemem.core.identity import scope_id as identity_scope
from quotemem.core.platform_files import open_private_file
from quotemem.core.privacy_rule import SECRET_MARK, contacts, hide, written
from quotemem.core.privacy_words import MARKS
from quotemem.core.run_inputs import PrivacyPosition
from quotemem.core.settings import KEEP, OFF, PRIVACY_DATA, Settings, Snapshot, of_folder

INLINE_MASK_BYTES: Final = 65_536
"""An answer up to this size with contacts alone to look for is read on the event loop."""


class Stored(Protocol):
    """The store, as these rules read it (``agent.admin.AgentStore``)."""

    def cut_messages(self, user_id: str) -> Iterable[tuple[str, Sequence[int]]]:
        """A user's stored messages that were cut into parts, each with where a part begins."""
        ...

    def arrived(self, user_id: str, session_id: str, request_id: str) -> KnownAdd | None:
        """The Add the store holds under these ids; None for a new one."""
        ...

    def contacts_said(self, user_id: str, asked: Collection[str]) -> Mapping[str, str]:
        """A spelling in which a stored message or memory of the user still says each of the
        contacts ``asked`` (``pii.contact_key``), by its key."""
        ...


class KnownAdd(NamedTuple):
    """An Add the store holds: the position it first arrived under, None for one that keeps
    none (`Rules.again`), its words and the names they are said under."""

    position: PrivacyPosition | None
    texts: Sequence[str]
    names: Sequence[str]


def mark_kept_store(workspace: Path) -> None:
    """Write the store's mark of a folder that keeps or kept secrets (``PORT_MARKER``): its
    store then refuses an Add from a process without the checks of forgotten kept values."""
    path = workspace / PORT_MARKER
    if path.exists():
        return
    descriptor = open_private_file(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write('{"version": 1}\n')


REMOVAL_FILE: Final = "kept-removal"
"""The job of a removal of kept privacy data, there from its first change to its proof
(``agent.privacy_removal``)."""


def refuse_unfinished(folder: Path) -> None:
    """Refuse what a removal of kept privacy data does not allow beside it: to keep more, or to
    read the folder for another one.

    Raises:
        QuoteMemError: ``removal_unfinished``.
    """
    if (folder.expanduser() / REMOVAL_FILE).exists():
        raise QuoteMemError("removal_unfinished", (
            "The removal is not finished: let it go on or end it on the console's Settings page "
            "or with `quotemem remove-kept`"))


def followed(settings: Settings, workspace: Path,
             after: Callable[[], None] = lambda: None) -> Settings:
    """``settings`` that keep the mark of a store that holds something from a Keep: it is
    there now, for the store reads it while it opens, and before the switch is first turned to
    ``keep``. ``after`` runs once a change is in force in such a folder. While a removal is not
    finished the switch does not turn to ``keep``."""
    def prepare(coming: str) -> None:
        if coming == KEEP:
            refuse_unfinished(settings.folder)
            mark_kept_store(workspace)

    def then(now: Snapshot) -> None:
        if now[PRIVACY_DATA].held:
            after()

    if settings.now()[PRIVACY_DATA].held:
        mark_kept_store(workspace)
    settings.follow(PRIVACY_DATA, prepare=prepare, after=then)
    return settings


class Values(Protocol):
    """The values a folder registered, with the detector (``KeptSecrets.matcher``)."""

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False,
                pieces: bool = False) -> SecretMatcher: ...


class _Detector:
    """The detector alone: a folder that registered nothing."""

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False,
                pieces: bool = False) -> SecretMatcher:
        return SecretMatcher()


def _none(_user_id: str | None) -> SecretMatcher | None:
    return None


def _hide(texts: Sequence[str], matcher: SecretMatcher,
          names: Sequence[str] = ()) -> tuple[list[str], int, int]:
    """``texts``, said one after the other, and then the ``names`` they are said under, with
    every value ``matcher`` finds and then every contact taken out; how many of each. A marker
    in a text is no value, so a hidden text is hidden unchanged."""
    masked = mask_across(texts, matcher, names)
    secrets = sum(after.count(REDACTION) - before.count(REDACTION)
                  for before, after in zip((*texts, *names), masked, strict=True))
    hidden = [redact_pii(text) for text in masked]
    return [text for text, _ in hidden], secrets, sum(count for _, count in hidden)


def fixed_form(text: str) -> str:
    """``text`` with one mark for every secret and one for each kind of contact, also where
    another tool took it out: a message has the same form as typed and as a plugin redacts it.
    It holds no value the detector finds."""
    return SECRET_MARK.sub(MARKS["secret"], hide(text)[0])


def has_mark(text: str) -> bool:
    """Whether a value was taken out of ``text``, here or by the tool that sent it."""
    return SECRET_MARK.search(text) is not None or any(mark in text for mark in MARKS.values())


@dataclass(frozen=True)
class Arrived:
    """What an Add may store of its texts.

    Attributes:
        texts: The words of its messages.
        names: The names they are said under.
        secrets: How many secrets were taken out.
        contacts: How many email addresses and phone numbers were taken out.
        registers: What it keeps and the registry must hold first (`Rules.register`).
    """

    texts: tuple[str, ...]
    names: tuple[str, ...] = ()
    secrets: int = 0
    contacts: int = 0
    registers: tuple[Registered, ...] = ()


@dataclass(frozen=True)
class Rules:
    """What holds at one moment (module docstring).

    Attributes:
        keep: The position is ``keep``. Only this module reads it.
        held: The folder holds something from a Keep, or keeps now.
        revision: The revision of the settings these rules belong to.
        values: The values the folder registered, with the detector.
        withheld: The values whose forget is not finished, hidden in either position.
        kept: The registry an Add's values go to; None without a service.
        first: The position under which a rebuild's Add first arrived, in the folder it is
            rebuilt from; None for every other request.
        known: The store holds the Add that is read (`again`).
    """

    keep: bool = False
    held: bool = False
    revision: int = 0
    values: Values = field(default_factory=_Detector)
    withheld: Matchers = _none
    kept: KeptSecrets | None = None
    first: PrivacyPosition | None = None
    known: bool = False

    @property
    def position(self) -> PrivacyPosition:
        """What the store keeps with an Add that arrives now."""
        return self.first or (KEEP if self.keep else OFF)

    def written(self, user_id: str, stored: PrivacyPosition | None, texts: Sequence[str],
                names: Sequence[str] = ()) -> PrivacyPosition:
        """Under which position the words of a stored Add, as a copy made under these rules
        holds them, were written. With Off the copy takes every value out, as Off does, and a
        folder that holds nothing from a Keep has none. Else it is the position the store kept
        with the Add (`_first`)."""
        return self._first(user_id, stored, texts, names) if self.keep and self.held else OFF

    def _first(self, user_id: str, stored: PrivacyPosition | None, texts: Sequence[str],
               names: Sequence[str]) -> PrivacyPosition:
        """The position a stored Add first arrived under. An Add of a version that kept none
        (``stored`` None) says it by its words: Off never stored a recognized value, so words
        that show one were kept, and all others count as Off."""
        if stored is not None:
            return stored
        _, secrets, contacts = _hide(texts, self.values.matcher(user_id), names)
        return KEEP if secrets or contacts else OFF

    def again(self, store: Stored, user_id: str, session_id: str, request_id: str) -> Rules:
        """The rules an Add with these ids is read under. One the store holds is read under the
        position it first arrived under, so its words come out as they did then and the store
        answers it as the Add it knows. A new one follows these rules, and so does every Add of
        a folder that never kept anything, and of a rebuild, whose words are read already."""
        if not self.held or self.first is not None:
            return self
        known = store.arrived(user_id, session_id, request_id)
        return self if known is None else replace(
            self, keep=self._first(user_id, *known) == KEEP, known=True)

    @property
    def as_sent(self) -> Rules:
        """The rules that leave an Add's words as they came. Only to ask the store whether it
        took exactly that Add (``AgentGateway._in_held_words``): nothing is stored by them."""
        return replace(self, keep=True)

    @property
    def one_form(self) -> bool:
        """Whether a message another tool said within minutes is told by its `fixed_form` alone.
        Not with Keep: two passwords have one form, and both are to be saved."""
        return not self.keep

    @property
    def removes_kept(self) -> bool:
        """Whether what a Keep left may be removed for good (``agent.privacy_removal``)."""
        return not self.keep

    @property
    def verbatim(self) -> bool:
        """Whether what arrives is stored as written. Else each text is read first, one that
        cannot be read whole is refused, and an import promises other words."""
        return self.keep

    @property
    def by_value(self) -> bool:
        """Whether an arriving text is compared with registered values, which reads every word
        and never runs on the event loop."""
        return self.held

    @property
    def sweeps(self) -> bool:
        """Whether a forget may have registered values to remove everywhere (a sweep)."""
        return self.held

    # Arriving ---------------------------------------------------------------------------
    def arriving(self, user_id: str, texts: Sequence[str],
                 names: Sequence[str] = ()) -> Arrived:
        """What an Add may store: with Keep its texts as written and what they register, else
        every recognized value taken out, whatever its client declared: those a detector
        finds, also across two messages, and those the folder registered for this user."""
        if self.keep:
            named = (Registered(one.kind, one.values) for one in registrations(names))
            return Arrived(tuple(texts), tuple(names),
                           registers=(*registrations(texts), *named))
        shown, secrets, contacts = _hide(texts, self.values.matcher(user_id), names)
        return Arrived(tuple(shown[:len(texts)]), tuple(shown[len(texts):]), secrets, contacts)

    def register(self, user_id: str, arrived: Arrived, *, session_id: str | None,
                 request_id: str | None, store: Stored | None = None) -> None:
        """Record what an Add keeps, before the store gets it: its values, where its short
        ones were said, and what the parts of its messages hold of a value their boundary
        cuts. With ``store``, the user's stored messages are read for the new values too. An
        Add the store holds was recorded when it first arrived: its values may be removed since.

        Raises:
            QuoteMemError: ``service_unhealthy`` when any of it cannot be recorded: a value
                nobody recorded could not be hidden later by its characters, so the Add must
                not be stored.
        """
        if not self.keep or self.known:
            return
        try:
            registry = None if self.kept is None else self.kept.registry()
            if self.kept is None or registry is None:
                raise QuoteMemError("keyring_unavailable", "The store key is unavailable")
            if arrived.registers:
                registry.register(user_id, arrived.registers, session_id=session_id,
                                  request_id=request_id)
            self.kept.read_add(user_id, arrived.texts)
            if store is not None:
                self.kept.read_stored(store.cut_messages, (user_id,))
        except Exception as error:
            raise QuoteMemError("service_unhealthy", (
                "What this message holds could not be recorded, so it was not saved; send it "
                "again")) from error

    def asked(self, text: str, user_id: str | None) -> str:
        """What a Search ranks with and sends on to be embedded: with Off never more than its
        record keeps, so a Search by a hidden value finds nothing."""
        return text if self.keep else self.recorded(text, user_id)

    def stated(self, text: str, user_id: str | None, store: Stored | None = None) -> str:
        """What a forget by statement reads: as `asked`, but with Off a value that the user's
        stored text may still hold stays, so the forget finds it: a secret the folder
        registered for the user as said, and a contact in a spelling it is stored in. The
        ``store`` is asked only when the words name a contact, and never in a folder that kept
        nothing. A contact it does not hold becomes its mark, and a forget by meaning still
        finds what said one. No provider receives a value (`Privacy.provider`), no answer shows
        it, and what the forget leaves of these words holds none (`Privacy.left_marks`)."""
        if self.keep:
            return text
        matcher = self.values.matcher(user_id, forgotten=True)
        named = replace(matcher, detect=False).spans(text)
        # A span holding a registered value stays whole.
        left = replaced(text, [
            (kind, start, end) for kind, start, end in matcher.spans(text)
            if not any(start < high and low < end for _, low, high in named)])
        asked = {one: contact_key(left[one.start:one.end]) for one in contacts(left)}
        held: Mapping[str, str] = {}
        if asked and self.held and store is not None and user_id:
            held = store.contacts_said(user_id, frozenset(asked.values()))
        return written(left, asked, lambda one: held.get(asked[one], MARKS[one.group]))

    def recorded(self, text: str, user_id: str | None) -> str:
        """What the record of a Search keeps, in either position."""
        return marked(text, self.marks(text, user_id))

    def marks(self, text: str, user_id: str | None) -> list[Mark]:
        """Where `recorded` takes a value out of ``text``: every secret, then every contact of
        what is left."""
        (secrets,) = self.values.matcher(user_id, forgotten=True).spans_across((text,))

        def said(at: int) -> int:
            for _, start, end in secrets:
                if at < start + len(REDACTION):
                    break
                at += end - start - len(REDACTION)
            return at

        return sorted((*((start, end, REDACTION) for _, start, end in secrets),
                       *((said(one.start), said(one.end), MARKS[one.group])
                         for one in contacts(replaced(text, secrets)))))

    # Leaving ----------------------------------------------------------------------------
    def leaving(self) -> PrivacySnapshot:
        """What the projection of an answer reads (``agent.privacy_projection``): with Off
        every contact is hidden and, in a folder that holds something from a Keep, every value
        it registered (forgotten ones too) and every value the detector finds; in either
        position every value whose forget is not finished. Each matcher is read once."""
        if not self.held and not self.keep:
            return PII_ONLY

        def stored(user_id: str | None) -> SecretMatcher:
            return self.values.matcher(user_id, forgotten=True, pieces=True)

        return PrivacySnapshot(keep=self.keep, hidden=not self.keep, stored=cache(stored),
                               withheld=cache(self.withheld), pii=not self.keep)


NOTHING_KEPT: Final = Rules()
"""The rules of a folder that never kept privacy data, with the switch off."""


def position_headers(view: PrivacySnapshot) -> tuple[tuple[bytes, bytes], ...]:
    """What a client is told of the position an answer leaves under."""
    return ((SECRETS_HEADER, KEPT),) if view.keep else ()


def on_event_loop(view: PrivacySnapshot, size: int) -> bool:
    """Whether an answer of ``size`` bytes may be read where it is delivered. Only a short one
    with contacts alone to look for: a thread for each would cost more and reorder answers,
    and registered values are never matched there."""
    return view is PII_ONLY and size <= INLINE_MASK_BYTES


@dataclass
class Privacy:
    """The rules of one service (module docstring). Without settings, as a composition in code
    has none, the position is ``off`` in a folder that holds nothing.

    Attributes:
        settings: The owner of the position.
        kept: The registry of what the folder keeps.
        withheld: The values whose forget is not finished (``value_sweeps.ValueSweeps``).
    """

    settings: Settings | None = None
    kept: KeptSecrets | None = None
    withheld: Matchers = _none

    @classmethod
    def of_service(cls, settings: Settings, folder: Path, workspace: Path) -> Privacy:
        """The rules of the service that runs on ``folder``."""
        return cls(settings, KeptSecrets(
            folder, workspace, holds=lambda: settings.now()[PRIVACY_DATA].held))

    @staticmethod
    def of_folder(folder: Path, environment: Mapping[str, str] | None = None, *,
                  position: str | None = None) -> Rules:
        """The rules of a stopped store (``core.settings.of_folder``), for an export, its
        listing and a copy; with ``position``, those of that position. Writes nothing.

        Raises:
            QuoteMemError: ``schema_invalid`` for a setting that cannot be read. Reading the
                values raises ``keyring_unavailable`` or ``keyring_invalid``.
        """
        folder = folder.expanduser()
        now = of_folder(folder, environment or {})
        values = _FolderValues(folder)
        return Rules((position or now[PRIVACY_DATA].value) == KEEP, now[PRIVACY_DATA].held,
                     now.revision, values, values.withheld)

    def now(self) -> Rules:
        """The rules now, frozen."""
        if self.settings is None:
            return NOTHING_KEPT
        now = self.settings.now()
        return Rules(now[PRIVACY_DATA].value == KEEP, now[PRIVACY_DATA].held, now.revision,
                     self.kept or _Detector(), self.withheld, self.kept)

    def let_go(self) -> None:
        """Nothing that a Keep left is in the folder any more.

        Raises:
            QuoteMemError: As ``Settings.let_go``.
        """
        if self.settings is not None:
            self.settings.let_go(PRIVACY_DATA)

    def replaying(self, first: PrivacyPosition | None) -> Privacy:
        """The rules for an Add that a rebuild sends again. In a folder that holds something from
        a Keep its words are stored as they come, also while the switch hides them, and filed
        under the position it ``first`` arrived under, ``off`` for a journal that says none."""
        return _Replaying(self.settings, self.kept, self.withheld, first or OFF)

    def version(self) -> tuple[int, int | None]:
        """Where the settings and the registered values stand: what was read under two versions
        is read again. Read without a lock, so the event loop may ask."""
        return (0 if self.settings is None else self.settings.now().revision,
                None if self.kept is None else self.kept.generation)

    def recorded(self, text: str, user_id: str | None) -> str:
        """What the record of a Search keeps (`Rules.recorded`)."""
        return self.now().recorded(text, user_id)

    def left_marks(self, scope_id: str, text: str) -> list[Mark]:
        """Where a value stands in ``text``, the person's words, that the tombstone of a forget
        in this scope does not say (``core.forgotten_values``). With Keep it says them all: a
        tool's repetition of a forgotten value is told by the value. With Off none."""
        rules = self.now()
        if rules.keep:
            return []
        registry = None if self.kept is None else self.kept.registry()
        user = None if registry is None else next((
            user for user in registry.users() if identity_scope("user", user) == scope_id), None)
        return (NOTHING_KEPT if user is None else rules).marks(text, user)

    def provider(self) -> SecretMatcher:
        """The secret values no request to a model provider carries, read for each request:
        what the detector finds and every value the folder registered."""
        return SecretMatcher() if self.kept is None else self.kept.wire()


@dataclass
class _Replaying(Privacy):
    """`Privacy.replaying`."""

    first: PrivacyPosition | None = None

    def now(self) -> Rules:
        now = super().now()
        return replace(now, keep=True, first=self.first) if now.held else now


class _FolderValues:
    """The values a folder registered, read without writing and only when a rule asks."""

    def __init__(self, folder: Path) -> None:
        workspace = folder / "workspace"
        self._stored = cache(lambda: recorded_matchers(folder, workspace))
        self._marked = cache(lambda: marked_values(folder, workspace))

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False,
                pieces: bool = False) -> SecretMatcher:
        return SecretMatcher() if user_id is None else self._stored()(user_id)

    def withheld(self, user_id: str | None) -> SecretMatcher | None:
        exact = None if user_id is None else self._marked()(user_id)
        return None if exact is None else SecretMatcher(exact=exact, detect=False)
