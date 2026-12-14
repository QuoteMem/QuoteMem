"""What every answer of the service may show of privacy data and forgotten values: one
projection.

Every answer the service sends passes `project_body` once, at its final delivery, after
every enrichment (``AgentGateway.__call__``); a stopped store's listing and an export pass
`project_document` or the same masks. Nothing else masks an answer. The rule reads one
`PrivacySnapshot`, taken at delivery from one snapshot of the privacy-data setting
(``secrets.SecretsSetting``):

- ``withheld``: every value whose forget is planned, marked or incomplete, and every long
  value a forget marked in the last days (``value_sweeps.ValueSweeps.hidden_values``);
- ``stored``: every value the folder registered, forgotten ones too, and every value the
  detector recognizes;
- ``pii``: with the setting off, every email address and phone number
  (``agent.pii.mask_pii``), whatever the folder kept.

How a route may show them is its `Disclosure` in `EGRESS`:

- `Disclosure.STORED` (stored text) and `Disclosure.METADATA` (answers that should hold
  none): ``withheld`` hidden; ``stored`` and ``pii`` hidden too with the setting off.
- `Disclosure.PREPARE` (a forget prepare): with the setting keep each stored value is named
  by its kind and, when long, its last characters (``secret_reads.describe``) and
  ``withheld`` is hidden; with it off all three are hidden.
- `Disclosure.REPORT` (what a forget did): ``stored`` and ``withheld`` hidden, and ``pii``
  with the setting off.
- `Disclosure.MEDIA`: project metadata as above. Only the declared image or thumbnail
  passes unchanged, after the vault checks the current forget state in this request.
- `Disclosure.STATIC` (the console's files): application text, not read.
- `Disclosure.PROVIDER` (a read result the service forwards to a model provider, by its
  ``provider:`` entry, `ASSIST_PROVIDER`): ``withheld``, ``stored`` and ``pii`` hidden
  whatever the setting, since a read the provider's model can transform (SQL) could carry
  a value past the request's own placeholders (``agent.routing``), which apply on top.

A route's sub-tree can carry its own disclosure (an Add's in-chat forget report is
``REPORT``). A route can also derive words from its stored text that it sends on their own
(`Egress.derived`): a listing's keywords, values, subjects' names and time words, a graph's
entity names, and either (and System data's names) in a read the assistant forwards. Those
are sent when a statement shows them in any case, but a value is hidden by its own
characters, so after the projection (``pii`` included) each such word that shows, in any
case, a value the snapshot's matchers hide (one they hold, or one found in the answer) is
dropped (`listed_words`, `graph_words`, `read_words`), or written as the marker where a row
keeps its place (`rows_words`): it holds the value, is a piece of it, or shares a run of
`SHOWN_RUN` of its characters with it (`_shows`). A read that masks each word on its own
(System data's names and speakers, ``api.memory_system``; an original message's speaker,
``api.memory_source``) writes the marker over such a word too
(`PrivacySnapshot.word_mask`).

Identifier fields and object keys pass the same rule without the detector or
``pii``, so a digest or an id is never rewritten but a kept value copied into one is
hidden; a route's `Egress.shown_ids` (ids it answers only to be shown) pass ``pii`` too. A
marker already written is never read again as a value, so projecting twice changes
nothing. With the setting keep, a folder that never kept privacy data has nothing to hide.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final, cast

from quotemem.agent.pii import mask_pii
from quotemem.agent.secret_reads import describe, identifier
from quotemem.agent.secrets import REDACTION, SecretMatcher, span_values
from quotemem.core.statement import folded

type Matchers = Callable[[str | None], SecretMatcher | None]
type Mask = Callable[[str], str]
type Shows = Callable[[str], bool]
"""Whether a word holds, in any case, a value the projection hid, or is a piece of one."""
type Derived = Callable[[object, Shows], object]
"""An answer, already projected, without the words it derives that `Shows` finds."""


class Disclosure(StrEnum):
    """How an answer may show kept and forgotten values (see the module docstring)."""

    MEDIA = "media"
    STORED = "stored"
    PREPARE = "prepare"
    REPORT = "report"
    METADATA = "metadata"
    STATIC = "static"
    PROVIDER = "provider"


@dataclass(frozen=True)
class Egress:
    """One owned route: its disclosure, the sub-trees with their own, whether it streams
    server-sent events (each event projected on its own), the fields that carry an
    image as a data URI (`media`), passed unread: an image is no text, and its route
    checks the user's current forget state (``agent.photos``), and the identifier fields it
    answers only to be shown (`shown_ids`: the activity log's user ids), which also hide
    every email address and phone number with the setting off. ``derived`` drops the words
    the route derives from its stored text that hold a hidden value (a route without
    parts)."""

    disclosure: Disclosure
    parts: Mapping[str, Disclosure] = field(default_factory=dict[str, Disclosure])
    events: bool = False
    media: frozenset[str] = frozenset()
    shown_ids: frozenset[str] = frozenset()
    derived: Derived | None = None


def _fields(value: object) -> dict[str, object] | None:
    """``value`` as a JSON object, or None when it is not one."""
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _items(value: object) -> list[object] | None:
    """``value`` as a JSON array, or None when it is not one."""
    return cast(list[object], value) if isinstance(value, list) else None


def _kept(value: object, shows: Shows, key: str | None = None) -> object:
    """A list without each entry whose text (an object entry's ``key``) `Shows` finds a
    hidden value in; anything that is not a list as it is."""
    items = _items(value)
    if items is None:
        return value
    kept: list[object] = []
    for item in items:
        fields = _fields(item)
        text = item if key is None else None if fields is None else fields.get(key)
        if not (isinstance(text, str) and shows(text)):
            kept.append(item)
    return kept


def _named(value: object, shows: Shows) -> object:
    """Each entry's ``names`` without those `Shows` finds a hidden value in."""
    entities = _items(value)
    if entities is None:
        return value
    found: list[object] = []
    for entity in entities:
        own = _fields(entity)
        names = None if own is None else own.get("names")
        found.append(entity if own is None or names is None else {
            **own, "names": _kept(names, shows, "name")})
    return found


def listed_words(document: object, shows: Shows) -> object:
    """A listing (``api.memory_list.MemoryListV1``) without the keywords, values, subjects'
    names and time words `Shows` finds a hidden value in (a time keeps its kind without its
    words); any other answer as it is."""
    listing = _fields(document)
    memories = None if listing is None else _items(listing.get("memories"))
    if listing is None or memories is None:
        return document
    shown: list[object] = []
    for memory in memories:
        fields = _fields(memory)
        if fields is None:
            shown.append(memory)
            continue
        own = dict(fields)
        keywords, values, subjects = own.get("keywords"), own.get("values"), own.get("subjects")
        if keywords is not None:
            own["keywords"] = _kept(keywords, shows)
        if values is not None:
            own["values"] = _kept(values, shows, "text")
        if subjects is not None:
            own["subjects"] = _named(subjects, shows)
        stated = _fields(own.get("time"))
        words = None if stated is None else stated.get("expression")
        if stated is not None and isinstance(words, str) and shows(words):
            own["time"] = {**stated, "expression": None}
        shown.append(own)
    return {**listing, "memories": shown}


def graph_words(document: object, shows: Shows) -> object:
    """A graph (``api.memory_graph.MemoryGraphV1``) without the entity names `Shows` finds a
    hidden value in; any other answer as it is."""
    graph = _fields(document)
    entities = None if graph is None else graph.get("entities")
    if graph is None or entities is None:
        return document
    return {**graph, "entities": _named(entities, shows)}


def rows_words(document: object, shows: Shows) -> object:
    """System data rows (``api.memory_system``) with each word a store derives, a subject's
    name (a row's ``name``) or a speaker's label (``speaker``), that `Shows` finds a hidden
    value in written as the marker, as the read's own mask writes it
    (`PrivacySnapshot.word_mask`) when its rule hides the value; any other answer as it is."""
    page = _fields(document)
    rows = None if page is None else _items(page.get("rows"))
    if page is None or rows is None:
        return document
    shown: list[object] = []
    for row in rows:
        own = _fields(row)
        shown.append(row if own is None else _marked(_marked(own, "name", shows), "speaker",
                                                     shows))
    return {**page, "rows": shown}


def _marked(row: Mapping[str, object], key: str, shows: Shows) -> Mapping[str, object]:
    word = row.get(key)
    return {**row, key: REDACTION} if isinstance(word, str) and shows(word) else row


def read_words(document: object, shows: Shows) -> object:
    """A read the assistant forwards to its provider (`ASSIST_PROVIDER`): a listing's or a
    graph's derived words dropped as their own routes drop them (`listed_words`,
    `graph_words`), System data's names and speakers marked (`rows_words`: the provider hides
    what the owner's own read may show); any other read as it is."""
    return rows_words(graph_words(listed_words(document, shows), shows), shows)


SHOWN_RUN: Final = 8
"""The longest run of a hidden value's characters (all of a shorter value) a derived word
may share with it: the first 8 characters of a value are as telling as the value."""


def _shows(found: set[str]) -> Shows:
    """Whether a word shows one of ``found``, all case-folded: it is a piece of one shorter
    than `SHOWN_RUN` (a longer piece shares a run), or it shares a run of `SHOWN_RUN`
    characters with one (all of a shorter one), which a word holding a value does too. The
    runs and short pieces are gathered once; a word is read in time linear in its length."""
    runs: dict[int, set[str]] = {}
    pieces: set[str] = set()
    for value in {folded(value) for value in found if value.strip()}:
        size = min(SHOWN_RUN, len(value))
        runs.setdefault(size, set()).update(
            value[start:start + size] for start in range(len(value) - size + 1))
        pieces.update(value[start:start + length] for length in range(1, size)
                      for start in range(len(value) - length + 1))

    def shows(text: str) -> bool:
        own = folded(text)
        return own in pieces or any(own[start:start + size] in shared
                                    for size, shared in runs.items()
                                    for start in range(len(own) - size + 1))

    return shows


_STORED: Final = Egress(Disclosure.STORED)
_METADATA: Final = Egress(Disclosure.METADATA)
_PREPARE: Final = Egress(Disclosure.PREPARE, {"secrets": Disclosure.REPORT})
_FORGET_REPORT: Final = Egress(Disclosure.REPORT)
_ADD: Final = Egress(Disclosure.STORED, {"agent": Disclosure.REPORT,
                                         "secrets": Disclosure.REPORT})
_LISTING: Final = Egress(Disclosure.STORED, derived=listed_words)
_GRAPH: Final = Egress(Disclosure.STORED, derived=graph_words)
CONSOLE_API: Final = "/console/api/"
ASSIST_PROVIDER: Final = "provider:/console/api/assist"
"""The console assistant's provider request: every read its tools and its screen context
make passes `project_document` under this entry before the model sees it
(``agent.console.app``); the panel's memory cards are built from the same results, so they
show no privacy data either."""

EGRESS: Final[Mapping[str, Egress]] = {
    # The product routes (``agent.gateway``).
    "/memory/add": _ADD,
    "/memory/search": _STORED,
    "/memory/history": _STORED,
    "/memory/provenance": _STORED,
    "/memory/add-results": _STORED,
    "/memory/forget/read": _STORED,
    "/memory/forget/prepare": _PREPARE,
    "/memory/forget/confirm": _FORGET_REPORT,
    "/memory/list": _LISTING,
    "/memory/graph": _GRAPH,
    "/memory/graph/mark": _METADATA,
    "/memory/system/tables": _STORED,
    "/memory/system/rows": _STORED,
    "/memory/system/stats": _STORED,
    "/memory/sessions": _STORED,
    "/memory/messages": _STORED,
    "/health": _METADATA,
    "/agent/ready": _METADATA,
    "/agent/listener": _METADATA,
    "/agent/status": _METADATA,
    "/agent/history": _METADATA,
    "/agent/admin/delete-user": _METADATA,
    "/agent/admin/repair": _METADATA,
    "/agent/cloud/": _METADATA,
    "/agent/import/": _METADATA,
    "/agent/console/code": _METADATA,
    "/agent/privacy": _METADATA,
    "/console": Egress(Disclosure.STATIC),
    "/console/": Egress(Disclosure.STATIC),
    # The console's API (``agent.console.app.API_ROUTES``), each by its whole path.
    "/console/api/session": _METADATA,
    "/console/api/logout": _METADATA,
    "/console/api/overview": _METADATA,
    "/console/api/places": _METADATA,
    "/console/api/clients": _METADATA,
    "/console/api/activity": Egress(Disclosure.METADATA, shown_ids=frozenset({"user_id"})),
    "/console/api/users": _METADATA,
    "/console/api/privacy": _METADATA,
    "/console/api/tray": _METADATA,
    "/console/api/providers": _METADATA,
    "/console/api/providers/change": _METADATA,
    "/console/api/graph_mark": _METADATA,
    "/console/api/imports": _METADATA,
    "/console/api/import/preview": _METADATA,
    "/console/api/import/start": _METADATA,
    "/console/api/import/control": _METADATA,
    "/console/api/assist/status": _METADATA,
    "/console/api/delete-user": _METADATA,
    "/console/api/memories": _LISTING,
    "/console/api/history": _STORED,
    "/console/api/provenance": _STORED,
    "/console/api/search": _STORED,
    "/console/api/graph": _GRAPH,
    "/console/api/system/tables": _STORED,
    "/console/api/system/rows": _STORED,
    "/console/api/system/stats": _STORED,
    "/console/api/sessions": _STORED,
    "/console/api/messages": _STORED,
    "/console/api/assist": _STORED,
    "/console/api/assist/stream": Egress(Disclosure.STORED, events=True),
    "/console/api/add": _ADD,
    "/console/api/forget/prepare": _PREPARE,
    "/console/api/forget/confirm": _FORGET_REPORT,
    "/console/api/cloud/": _METADATA,
    "/console/api/attachments/index": _METADATA,
    "/console/api/attachments/thumbs": Egress(Disclosure.MEDIA, media=frozenset({"thumb"})),
    "/console/api/attachment/get": Egress(Disclosure.MEDIA, media=frozenset({"image"})),
    "/console/api/attachment/put": _METADATA,
    "/console/api/attachment/tag": _METADATA,
    "/console/api/attachment/untag": _METADATA,
    "/console/api/attachment/remove": _METADATA,
    "/console/api/attachment/keep": _METADATA,
    "/console/api/figures": _METADATA,
    "/console/api/figures/index": _METADATA,
    "/console/api/subject-photos": Egress(Disclosure.MEDIA, media=frozenset({"thumb"})),
    "/console/api/subject-photo/get": Egress(Disclosure.MEDIA, media=frozenset({"image"})),
    "/console/api/subject-photo/put": _METADATA,
    "/console/api/subject-photo/remove": _METADATA,
    "/console/api/subject-photo/keep": _METADATA,
    "/console/api/subject-photo/permit": _METADATA,
    # What the service's own reads forward to a model provider, by name (no request path).
    ASSIST_PROVIDER: Egress(Disclosure.PROVIDER, derived=read_words),
}
"""Every route the service answers, by path, and every read result it forwards to a model
provider, by its ``provider:`` name; a key ending in ``/`` covers the paths it begins (the
longest wins; the console's files never cover its API). A path not listed is projected as
`Disclosure.METADATA`."""


def _listed(path: str) -> Egress | None:
    found = EGRESS.get(path)
    if found is not None:
        return found
    prefixes = [key for key in EGRESS if key.endswith("/") and path.startswith(key) and not (
        path.startswith(CONSOLE_API) and not key.startswith(CONSOLE_API))]
    return EGRESS[max(prefixes, key=len)] if prefixes else None


def egress(path: str) -> Egress:
    """The route ``path`` answers as (`EGRESS`); `Disclosure.METADATA` when not listed."""
    return _listed(path) or _METADATA


def registered(path: str) -> bool:
    """Whether ``path`` is one of `EGRESS` (by itself or under a listed prefix)."""
    return _listed(path) is not None


@dataclass(frozen=True)
class PrivacySnapshot:
    """One delivery's view of the privacy-data setting and the values (see the module
    docstring), from one snapshot of the setting (``secrets.SecretsSetting``).

    Attributes:
        keep: Whether privacy data is shown (the setting keep).
        hidden: Whether kept values are hidden at read (off in a folder that kept them).
        stored: Each user's registered values (forgotten too) with the detector; None for
            every user.
        withheld: Each user's values whose forget is not settled; None when there are none.
        pii: Whether every email address and phone number is hidden (the setting off).
    """

    keep: bool
    hidden: bool
    stored: Matchers
    withheld: Matchers
    pii: bool = False

    def masks(self, disclosure: Disclosure, user_id: str | None,
              found: set[str] | None = None) -> tuple[Mask, Mask] | None:
        """The mask of stored text and the mask of identifiers and keys for ``disclosure``;
        None when it hides nothing. ``found`` gathers each value the matchers hide: those
        they hold by their own characters and those the masks find."""
        if disclosure is Disclosure.STATIC:
            return None
        withheld = self.withheld(user_id)
        stored = self.stored(user_id) if self.hidden or disclosure in {
            Disclosure.REPORT, Disclosure.PREPARE, Disclosure.PROVIDER} else None
        hiding = [matcher for matcher in (withheld, stored) if matcher is not None]
        # What reaches a model provider never holds privacy data, whatever the setting:
        # a read it can transform (SQL) could carry a value past the wire's placeholders.
        pii = self.pii or disclosure is Disclosure.PROVIDER
        if not hiding and not pii:
            return None
        if found is not None:
            found.update(value for matcher in hiding if matcher.exact is not None
                         for value in matcher.exact.values)
        names = _hiding([replace(matcher, detect=False) for matcher in hiding], found)
        if disclosure is Disclosure.PREPARE and self.keep and stored is not None:
            return _described(stored, withheld), names
        text = _hiding(hiding, found)
        return (_then_pii(text), names) if pii else (text, names)

    def word_mask(self, disclosure: Disclosure, user_id: str | None) -> Mask | None:
        """The mask of a word a read derives and masks on its own (a subject's name in
        System data, ``api.memory_system``) for ``disclosure``: the whole word written as
        ``[redacted credential]`` when it shows, in any case, a value the matchers hold
        (`_shows`), else the mask of stored text; None when nothing is hidden."""
        found: set[str] = set()
        masks = self.masks(disclosure, user_id, found)
        if masks is None:
            return None
        text = masks[0]
        shows = _shows(found) if found else None
        return lambda word: REDACTION if shows is not None and shows(word) else text(word)


NOTHING: Final = PrivacySnapshot(keep=False, hidden=False, stored=lambda _: None,
                                 withheld=lambda _: None)
"""A snapshot that hides nothing (a folder that never kept privacy data, read with the
setting keep, or a bench that keeps none)."""

PII_ONLY: Final = PrivacySnapshot(keep=False, hidden=False, stored=lambda _: None,
                                  withheld=lambda _: None, pii=True)
"""The snapshot of a folder that never kept privacy data, with the setting off: it hides
every email address and phone number (stored before the setting existed, or by a store
that kept them), nothing else."""


def _then_pii(mask: Mask) -> Mask:
    """``mask``, then every email address and phone number hidden (``agent.pii.mask_pii``,
    which leaves the markers it and ``mask`` wrote alone)."""
    if mask is _as_written:
        return mask_pii
    return lambda text: mask_pii(mask(text)) if text else text


def _spans(matchers: list[SecretMatcher], text: str) -> list[tuple[str, int, int]]:
    """The values ``matchers`` find in ``text``, merged, none inside a marker already
    written (so a projected text projected again is unchanged)."""
    if not text:
        return []
    found = sorted((span for matcher in matchers for span in matcher.spans(text)),
                   key=lambda span: (span[1], span[2]))
    markers: list[tuple[int, int]] = []
    start = text.find(REDACTION)
    while start != -1:
        markers.append((start, start + len(REDACTION)))
        start = text.find(REDACTION, start + len(REDACTION))
    merged: list[tuple[str, int, int]] = []
    for kind, begin, end in found:
        if any(begin < stop and first < end for first, stop in markers):
            continue
        if merged and begin <= merged[-1][2]:
            last = merged[-1]
            merged[-1] = (last[0], last[1], max(last[2], end))
        else:
            merged.append((kind, begin, end))
    return merged


def _written(text: str, spans: list[tuple[str, int, int]], name: Callable[[str, str], str],
             ) -> str:
    if not spans:
        return text
    pieces: list[str] = []
    cursor = 0
    for kind, start, end in spans:
        pieces.extend((text[cursor:start], name(kind, text[start:end])))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _as_written(text: str) -> str:
    """The mask that hides nothing: `_Projection` does not read what only it would."""
    return text


def _hiding(matchers: list[SecretMatcher], found: set[str] | None = None) -> Mask:
    if not matchers:
        return _as_written

    def hide(text: str) -> str:
        spans = _spans(matchers, text)
        if found is not None and spans:
            found.update(value for _, value in span_values(text, spans))
        return _written(text, spans, lambda _kind, _value: REDACTION)

    return hide


def _described(stored: SecretMatcher, withheld: SecretMatcher | None) -> Mask:
    """Each stored value named as ``secret_reads.describe`` names it, each withheld one
    hidden."""
    def name(text: str) -> str:
        hidden = _hiding([withheld])(text) if withheld is not None else text
        spans = _spans([stored], hidden)

        def described(kind: str, found: str) -> str:
            values = [value for _, value in span_values(found, [(kind, 0, len(found))])]
            return describe(kind, max(values, key=len) if values else found)

        return _written(hidden, spans, described)

    return name


class _Projection:
    """One answer's values under its masks: ``text`` for stored text, ``names`` for
    identifiers and object keys.

    A value the masks do not change is returned itself, never a copy, and an object of one
    shape (its keys, in order) is planned once: an answer repeats a few shapes thousands of
    times, and most of their fields are identifiers the masks may leave alone (`_as_written`).

    Args:
        text: The mask of stored text.
        names: The mask of identifiers and keys.
        media: Fields passed unread (`Egress.media`).
        shown: The mask of ``shown_ids`` fields, with all they hold; None for none.
        shown_ids: `Egress.shown_ids`.
    """

    def __init__(self, masks: tuple[Mask, Mask], *, media: frozenset[str] = frozenset(),
                 shown: Mask | None = None, shown_ids: frozenset[str] = frozenset()) -> None:
        self.text, self.names = masks
        self.media, self.shown_ids = media, shown_ids
        self.shown = None if shown is None else (
            self if masks == (shown, shown) else _Projection(
                (shown, shown), media=media, shown=shown, shown_ids=shown_ids))
        self._plans: dict[tuple[bool, tuple[str, ...]], _Plan] = {}

    def read(self, value: object, *, name: bool = False) -> object:
        """``value`` projected, as an identifier when ``name``."""
        if isinstance(value, str):
            return (self.names if name else self.text)(value)
        if isinstance(value, list):
            return self._items(cast(list[object], value), name)
        if isinstance(value, dict):
            return self._fields(cast(dict[str, object], value), name)
        return value

    def _items(self, value: list[object], name: bool) -> list[object]:
        shown = value
        mask = self.names if name else self.text
        for index, item in enumerate(value):
            own = mask(item) if isinstance(item, str) else self.read(item, name=name)
            if own is not item:
                if shown is value:
                    shown = value.copy()
                shown[index] = own
        return shown

    def _fields(self, value: dict[str, object], name: bool) -> dict[str, object]:
        shape = (name, tuple(value))
        plan = self._plans.get(shape)
        if plan is None:
            plan = self._plans[shape] = self._plan(value, name)
        shown = value
        for key, mask, projection, as_name in plan.read:
            item = value[key]
            if not item:
                continue  # Null, zero or empty: nothing to read.
            own = mask(item) if isinstance(item, str) else projection.read(item, name=as_name)
            if own is not item:
                if shown is value:
                    shown = value.copy()
                shown[key] = own
        if plan.keys is None:
            return shown
        return {plan.keys[key]: item for key, item in shown.items()}

    def _plan(self, value: Mapping[str, object], name: bool) -> _Plan:
        """Which fields of one shape to read, under what, and its keys as written."""
        read: list[tuple[str, Mask, _Projection, bool]] = []
        for key in value:
            if key in self.media:
                continue
            own = self.shown if self.shown is not None and key in self.shown_ids else self
            as_name = name or identifier(key)
            mask = own.names if as_name else own.text
            if mask is not _as_written or self.shown is not None:
                read.append((key, mask, own, as_name))
        keys = {key: self.names(key) for key in value}
        return _Plan(tuple(read), None if all(
            key == written for key, written in keys.items()) else keys)


@dataclass(frozen=True)
class _Plan:
    """How `_Projection` reads the objects of one shape: each field it reads, the mask of its
    text, under which projection and whether as an identifier; and the keys as written when
    one changes."""

    read: tuple[tuple[str, Mask, _Projection, bool], ...]
    keys: dict[str, str] | None


def _memo(masks: tuple[Mask, Mask] | None) -> tuple[Mask, Mask] | None:
    """``masks`` reading each distinct text once (keys and ids repeat in one answer)."""
    if masks is None:
        return None

    def once(mask: Mask) -> Mask:
        if mask is _as_written:
            return mask
        seen: dict[str, str] = {}

        def read(text: str) -> str:
            found = seen.get(text)
            if found is None:
                found = seen[text] = mask(text)
            return found

        return read

    return once(masks[0]), once(masks[1])


def project_document(document: object, route: Egress, snapshot: PrivacySnapshot,
                     user_id: str | None = None) -> object:
    """``document`` as ``route`` may show it under ``snapshot``, then without the words it
    derives that hold a value the projection hid (`Egress.derived`)."""
    found: set[str] = set()
    masks = _memo(snapshot.masks(route.disclosure, user_id,
                                 found if route.derived is not None else None))
    if not route.parts:
        if masks is None:
            return document
        # Ids the route answers only to be shown hide email addresses and phone numbers too.
        shown = _then_pii(masks[1]) if snapshot.pii and route.shown_ids else None
        projected = _Projection(masks, media=route.media, shown=shown,
                                shown_ids=route.shown_ids).read(document)
        if route.derived is None or not found:
            return projected
        return route.derived(projected, _shows(found))
    if not isinstance(document, dict):
        return document if masks is None else _Projection(
            masks, media=route.media).read(document)
    fields: dict[str, object] = {}
    for key, item in cast(dict[str, object], document).items():
        part = route.parts.get(key)
        own = masks if part is None else _memo(snapshot.masks(part, user_id))
        fields[key if masks is None else masks[1](key)] = (
            item if own is None or key in route.media else _Projection(
                own, media=route.media).read(item, name=identifier(key)))
    return fields


def project_body(body: bytes, route: Egress, snapshot: PrivacySnapshot,
                 user_id: str | None = None) -> bytes:
    """An answer body as ``route`` may show it; a body that is not JSON is projected as
    text, an event stream event by event. An unchanged body is returned as it was."""
    if not body or route.disclosure is Disclosure.STATIC:
        return body
    if route.events:
        return b"".join(_event(line, route, snapshot, user_id)
                        for line in body.splitlines(keepends=True))
    try:
        document: object = json.loads(body)
    except (ValueError, RecursionError):
        masks = snapshot.masks(route.disclosure, user_id)
        if masks is None:
            return body
        text = body.decode("utf-8", errors="replace")
        masked = masks[0](text)
        return body if masked == text else masked.encode("utf-8")
    projected = project_document(document, route, snapshot, user_id)
    if projected is document or projected == document:
        return body
    return json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _event(line: bytes, route: Egress, snapshot: PrivacySnapshot, user_id: str | None,
           ) -> bytes:
    if not line.startswith(b"data: "):
        return line
    ending = line[len(line.rstrip(b"\r\n")):]
    data = line[len(b"data: "):len(line) - len(ending)]
    return b"data: " + project_body(data, replace(route, events=False), snapshot,
                                    user_id) + ending


def hides_anything(route: Egress, snapshot: PrivacySnapshot) -> bool:
    """Whether ``route`` under ``snapshot`` may change an answer (an answer too large to
    hold is refused when it may)."""
    return snapshot.masks(route.disclosure, None) is not None or any(
        snapshot.masks(part, None) is not None for part in route.parts.values())
