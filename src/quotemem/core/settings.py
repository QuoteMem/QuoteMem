"""The service's settings: the one owner of their values (`Settings`).

`core.settings_table` holds the table and reads what a start says. A setting is a **switch** (a
person turns it while the service runs, it acts at once and is remembered), a value given when
the service **starts**, or a value fixed when a memory **folder** is made. Only a switch can be
changed (`Settings.change`). The models are one switch made of many settings, so a choice of
them holds a key together with the address it is for; ``agent.provider_settings`` checks and
tests a new one before it is chosen here.

A switch follows the last word. The folder holds the person's choice and the last start value
that was given (`Record`), in `SETTINGS_FILE` or, for privacy data, in a file of its own that a
copy to the cloud takes along. At a start (`resolve`):

1. a start value that is not the last given one and says something else than the choice wins,
   and the choice is dropped;
2. otherwise the choice counts;
3. otherwise the start value;
4. otherwise, for a setting that hides or shows what is stored (``earlier`` ``shown``), the
   value in force at the last run, and for any other the default.

``--lock-settings on`` turns this off for the run: a start value always counts and no switch
can be changed. Choice and last given value stay in the folder as they were, so the next start
without the lock goes on where the last one without it stopped. The same holds for the models
alone when a desktop program starts the service with its own (`Given.fixed`).

A command on a stopped store (`of_folder`) resolves as a start in its shell would, with one
difference: it does not go back to a choice the lock set aside in the last run, unless the
shell says the same. So it never shows what the last run hid without a new word.

A folder that is made from another one (``quotemem rebuild``) starts with what that one
remembers (`carry`).

`Settings.open` checks every value and writes nothing. `Settings.commit_start` writes what the
start changed, once the store is open. `Settings.now` is one frozen `Snapshot`: a request takes
one and asks it for everything it does. Its report says every switch, every other setting that is
not at its default, and in a sentence each what a start says that does nothing. A rule between
several settings (`Settings.require`) holds at the start and after every change.

``python -m quotemem.core.settings --table`` prints the table of ``docs/configuration.md``.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, cast

from quotemem.core import privacy_epoch, privacy_rule, service_log
from quotemem.core.clock import now_ms as _now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import NotFlushed, read_private, replace_private
from quotemem.core.privacy_words import MARKS
from quotemem.core.settings_table import (
    KEEP,
    LOCK_SETTINGS,
    MODELS,
    OFF,
    ON,
    PARTS,
    PRIVACY_DATA,
    PRIVACY_FILE,
    SETTINGS_FILE,
    SWITCHES,
    TABLE,
    UNATTENDED,
    Acts,
    Earlier,
    Given,
    Setting,
    Start,
    amount_of,
    default_of,
    documented,
    parts_of,
    read_start,
)

__all__ = [
    "CHOSEN", "DEFAULT_SOURCE", "FOLDER", "KEEP", "LAST_RUN", "LOCK_SETTINGS", "MODELS", "OFF",
    "ON", "PRIVACY_DATA", "PRIVACY_FILE", "SETTINGS_FILE", "SWITCHES", "TABLE", "UNSAVED", "Acts",
    "Changed", "Earlier", "Given", "Record", "Setting", "Settings", "Snapshot", "Start", "Value",
    "FORGET_SETTINGS", "active", "use",
    "hidden", "line", "masked", "of_folder", "of_start", "parts_of", "read_start", "resolve",
    "without_keys",
]

DEFAULT_SOURCE: Final = "default"
CHOSEN: Final = "chosen"
LAST_RUN: Final = "last_run"
FOLDER: Final = "folder"
UNSAVED: Final = "settings_not_saved"
"""The code of a start or a change that could not write the folder."""

IS_SET: Final = "set"
"""What stands for the value of a key or a token, and in the log for a text somebody wrote."""
_PART: Final = re.compile(r"([/\\])")
"""What stands between the parts of a path or an address."""
_INSIDE: Final = r"[^\s/\\?#&]"
"""A character inside a path component or query field."""
_RANDOM: Final = re.compile(r"(?=[a-z]*[0-9])(?=[0-9]*[a-z])[a-z0-9]{24,}", re.IGNORECASE)
"""Letters and digits without a break, as many as the service's own token has at least. No prose
stands in a setting, so fewer of them count here than in a message."""
_NOT_STARTED: Final = "the service did not start"
_ENTRY: Final = re.compile(r"[a-z][a-z0-9_]{0,40}")


def without_keys(text: str, *keys: str) -> str:
    """``text`` with a mark in place of each of ``keys`` that stands in it as a word or as a
    part of a path or an address. A short key inside another word is that word."""
    known = sorted({re.escape(key) for key in keys if key}, key=len, reverse=True)
    return re.sub(f"(?:(?<!{_INSIDE})|(?<==))(?:{'|'.join(known)})(?!{_INSIDE})", MARKS["secret"],
                  text) if known else text


@dataclass(frozen=True)
class Record:
    """What a folder remembers of one switch.

    Attributes:
        in_force: The value in force at the last run.
        choice: The person's choice; None without one. A setting that hides nothing has no
            entry then.
        chosen_at_ms: When it was made; None when that is not known.
        start: The last start value that was given, as `Setting.remembered` keeps it.
        first_on_ms: When the confirmed value was first in force; None if it never was.
        last_on_ms: When it was last known to be in force.
        unknown: What the file holds that this release does not know: another entry, or a word
            of a newer release for the choice or the start value. It is written back as it is
            until something takes its place, and does nothing.
    """

    in_force: str = field(repr=False)
    choice: str | None = field(default=None, repr=False)
    chosen_at_ms: int | None = None
    start: str | None = field(default=None, repr=False)
    first_on_ms: int | None = None
    last_on_ms: int | None = None
    unknown: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True)
class Value:
    """One setting as it is in force.

    Attributes:
        value: The value; empty for a setting that has no default and was not given.
        source: ``default``, ``chosen``, ``last_run``, ``folder`` (as the folder was made), or the
            flag or variable that gave it.
        file: The file that variable stands in, when it is one.
        chosen_at_ms: When the choice in force was made.
        start_value: What this start gave.
        held: The confirmed value was in force in this folder before, or is now: for privacy
            data, the folder may hold some.
        replaced_at_ms: When the choice was made that this start's value replaced.
        replaced: That choice.
        last_run: What was in force at the last run, when that was another value.
        set_aside: The choice the lock keeps from counting; a start without the lock goes back
            to it.
        set_aside_at_ms: When it was made.
        fixed: What keeps this setting alone from being changed in this run (`Given.fixed`).
    """

    value: str = field(repr=False)
    source: str
    chosen_at_ms: int | None = None
    start_value: str | None = field(default=None, repr=False)
    held: bool = False
    replaced: str | None = field(default=None, repr=False)
    replaced_at_ms: int | None = None
    last_run: str | None = field(default=None, repr=False)
    set_aside: str | None = field(default=None, repr=False)
    set_aside_at_ms: int | None = None
    file: str | None = None
    fixed: str | None = None


@dataclass(frozen=True)
class Snapshot:
    """Every setting at one moment; ``revision`` grows with each change. ``said`` is what the
    start and the folder say that does nothing, or something else than it did."""

    revision: int
    values: Mapping[str, Value]
    said: tuple[str, ...] = ()

    def __getitem__(self, name: str) -> Value:
        return self.values[name]

    @property
    def locked(self) -> bool:
        return self.values[LOCK_SETTINGS].value == ON

    def get(self, name: str) -> str | None:
        """The value of a setting; None where none counts."""
        return self.values[name].value or None

    def amount(self, name: str) -> float | None:
        """The number a setting has; None where it has none."""
        return amount_of(self.values[name].value)

    def fixed(self, name: str) -> str | None:
        """What keeps a switch from being changed in this run: the lock, or what fixes it
        alone; None when it can be changed."""
        return self.values[LOCK_SETTINGS].source if self.locked else self.values[name].fixed

    def shown(self, name: str, value: str | None = None) -> str:
        """The value of a setting in a report, or another ``value`` of it: a key or a token only
        as ``set``, of the models which parts have a value, and a text somebody wrote `marked`."""
        setting = TABLE[name]
        value = self.values[name].value if value is None else value
        if name == MODELS:
            return ", ".join(TABLE[part].label for part in PARTS if part in parts_of(value))
        if setting.secret:
            return IS_SET
        return self.marked(value) if setting.free else value

    def secret_values(self) -> set[str]:
        """Keys to protect in displayed and forwarded fields, including other model choices."""
        keys = {held.value for name, held in self.values.items() if TABLE[name].secret}
        if models := self.values.get(MODELS):
            for choice in (models.start_value, models.replaced, models.set_aside, models.last_run):
                if choice:
                    keys.update(part for name, part in parts_of(choice).items()
                                if name in PARTS and TABLE[name].secret)
        return keys

    def marked(self, text: str) -> str:
        """``text`` with a mark in place of each credential in it, for a key can stand in the
        line of another setting: a key of these settings, what the rule of privacy data takes
        for one, or a long random word. Each part of a path or an address is read on its own,
        for a long path is no random word."""
        text = without_keys(text, *self.secret_values())
        return "".join(_RANDOM.sub(MARKS["secret"], privacy_rule.hide(part, ("secret",))[0])
                       for part in _PART.split(text))

    def all_marked(self, document: Mapping[str, object]) -> dict[str, object]:
        """``document`` with each of its texts `marked`."""
        return {name: self.marked(value) if isinstance(value, str) else value
                for name, value in document.items()}

    def item(self, name: str) -> dict[str, object]:
        """One setting as the status, the routes and the command report it (`shown`). A page draws
        its row from this alone (``settingRow`` of the console): a switch says what it takes, what
        must be confirmed and what locks it, and any other setting how a start gives it."""
        setting, now = TABLE[name], self.values[name]
        item: dict[str, object] = {"name": name, "value": self.shown(name), "kind": setting.kind,
                                   "earlier": setting.earlier, "acts": setting.acts,
                                   "source": now.source}
        if now.file is not None:
            item["file"] = now.file
        if setting.kind != "switch":
            # What gave it this time counts before the other ways to give it.
            item["given_with"] = now.source if now.source in setting.said else (
                *setting.variables, setting.flag)[0]
        else:
            item["takes"] = setting.takes
            if setting.confirm is not None:
                item["confirm"] = setting.confirm
            if (fixed := self.fixed(name)) is not None:
                item["locked_by"] = fixed
        if now.chosen_at_ms is not None:
            item["chosen_at_ms"] = now.chosen_at_ms
        if now.start_value is not None and setting.kind == "switch":
            item["start_value"] = self.shown(name, now.start_value)
        if now.replaced is not None:
            item["replaced"] = {"value": self.shown(name, now.replaced),
                                "chosen_at_ms": now.replaced_at_ms}
        if now.set_aside is not None:
            item["set_aside"] = {"value": self.shown(name, now.set_aside),
                                 "chosen_at_ms": now.set_aside_at_ms}
        if now.last_run is not None:
            item["last_run"] = self.shown(name, now.last_run)
        if hidden(name, now):
            item["note"] = "kept_earlier_hidden"
        return item

    def items(self) -> list[dict[str, object]]:
        """Every switch, and each other setting that is not at its default."""
        return [self.item(name) for name, now in self.values.items()
                if TABLE[name].kind == "switch" or now.value != default_of(name)]

    def notes(self) -> list[str]:
        """What was said that does nothing, or something else than it did, a sentence each."""
        return [*self.said, *self._idle()]

    def _idle(self) -> Iterator[str]:
        """The settings somebody gave that have no effect, or not all of it, beside the others."""
        for name, now in self.values.items():
            setting = TABLE[name]
            if now.source in (DEFAULT_SOURCE, FOLDER) or (
                    setting.partly and now.value == default_of(name)):
                continue
            used = setting.used_with
            unused = setting.unused_with
            needed = [pair for pair in (used(now.value) if callable(used) else used)
                      if pair[0] in self.values]
            if needed and not any(self._has(*pair) for pair in needed):
                does = setting.partly or "does nothing here: it counts"
                yield (f"{now.source} {does} only with "
                       f"{' or '.join(_given_as(*pair) for pair in needed)}.")
            for pair in unused(now.value) if callable(unused) else unused:
                if self._has(*pair):
                    said = f"The chosen {setting.label}" if now.source == CHOSEN else now.source
                    yield f"{said} does nothing beside {_given_as(*pair)}."

    def _has(self, name: str, value: str) -> bool:
        """Whether a setting has this value, or any at all where ``value`` is empty."""
        held = self.values[name].value if name in self.values else ""
        return held == value if value else bool(held)

    def report(self) -> dict[str, object]:
        """The ``settings`` document of the status; ``lines`` are the items and the notes in
        words, which ``quotemem doctor`` and ``quotemem settings`` print."""
        items, notes = self.items(), self.notes()
        return {"revision": self.revision, "locked": self.locked, "items": items, "notes": notes,
                "lines": [*map(line, items), *notes]}

    def lines(self) -> list[str]:
        """`items` (`line`) and `notes`, in words."""
        return [*map(line, self.items()), *self.notes()]

    def logged(self) -> list[str]:
        """`lines` for the log, which holds no name, address or path (``core.service_log``): a
        text somebody wrote is only ``set``, whatever stands there by mistake."""
        return [*(line({**item, "value": IS_SET} if TABLE[cast(str, item["name"])].free else item)
                  for item in self.items()), *self.notes()]



def _given_as(name: str, value: str) -> str:
    """How a start gives a setting a value: ``QUOTEMEM_CHAT_REASONING=high``."""
    setting = TABLE[name]
    if setting.variables:
        return setting.variables[0] + (f"={value}" if value else "")
    return f"{setting.flag} {value}".rstrip()


def masked(report: Mapping[str, Any], mask: Callable[[str], str]) -> dict[str, object]:
    """A report (`Snapshot.report`) whose texts are masked: what somebody wrote as a free text (a
    name, a path, a model) and the notes. Its other words are the table's own, which a kept
    value may be by chance."""
    def shown(item: Mapping[str, Any]) -> dict[str, object]:
        texts = {"file", *(("value",) if TABLE[item["name"]].free else ())}
        return {key: mask(value) if key in texts else value for key, value in item.items()}

    items = [shown(item) for item in report["items"]]
    notes = [mask(note) for note in report["notes"]]
    return {**report, "items": items, "notes": notes, "lines": [*map(line, items), *notes]}


@dataclass(frozen=True)
class Changed:
    """An accepted change of the setting ``name``: the settings now, and whether something
    after the change failed (the flush of the folder, or what follows a change). The change
    holds nevertheless."""

    name: str
    now: Snapshot
    follow_up_failed: bool = False

    def answer(self) -> dict[str, object]:
        """What the routes and the command say of it: the setting as the status reports it,
        the new ``revision`` and, when something after the change failed, ``follow_up``."""
        return {**self.now.item(self.name), "revision": self.now.revision,
                **({"follow_up": "failed"} if self.follow_up_failed else {})}


def hidden(name: str, now: Value) -> bool:
    """Whether the folder may hold what the setting hides now: the confirmed value was in force."""
    setting = TABLE[name]
    return setting.earlier == "shown" and now.held and now.value != setting.confirm


def _day(at_ms: int) -> str:
    day = datetime.fromtimestamp(at_ms / 1000).astimezone()
    return f"{day.day} {day:%b %Y}"


def _choice(made: Mapping[str, Any]) -> str:
    """A reported choice in words: ``keep of 23 Dec 2026``."""
    at = made["chosen_at_ms"]
    return made["value"] + ("" if at is None else f" of {_day(at)}")


def line(item: Mapping[str, Any]) -> str:
    """One reported setting in words: ``privacy data: off (chosen on 23 Dec 2026); recognized
    values kept earlier are hidden``."""
    source, at = cast(str, item["source"]), item.get("chosen_at_ms")
    where = {DEFAULT_SOURCE: "the default", LAST_RUN: "as in the last run",
             FOLDER: "as this folder was made",
             CHOSEN: "chosen" if at is None else f"chosen on {_day(at)}"}.get(source, source)
    if "file" in item:
        where += f" in {item['file']}"
    if item["name"] == LOCK_SETTINGS and item["value"] == ON:
        return f"settings: locked at the start ({where})"
    setting, value = TABLE[item["name"]], cast(str, item["value"])
    text = f"{setting.label}: {setting.told(value)} ({where})"
    if "replaced" in item:
        text += f"; it replaces the choice {_choice(item['replaced'])}"
    elif "set_aside" in item:
        text += (f"; your choice {_choice(item['set_aside'])} counts again at the next start "
                 "without the lock, unless that start gives another value than the last one "
                 "without it did")
    elif "last_run" in item:
        text += f"; {item['last_run']} in the last run"
    return text + ("; recognized values kept earlier are hidden" if "note" in item else "")


def resolve(setting: Setting, record: Record | None, given: Given | None, *,
            locked: bool, stopped: bool = False) -> Value:
    """The value of a switch at a start or, with ``stopped``, for a command on a stopped store
    (module docstring)."""
    choice = None if record is None else record.choice
    chosen_at = None if record is None else record.chosen_at_ms
    locked = locked or given is not None and given.fixed
    replaced = choice is not None and record is not None and given is not None and (
        not locked and given.value != choice and setting.remembered(given.value) != record.start)
    # Only a locked run leaves another value in force than the choice.
    overruled = stopped and record is not None and choice not in (
        None, record.in_force, None if given is None else given.value)
    if given is not None and (locked or choice is None or replaced):
        value, source = given.value, given.said
    elif choice is not None and not overruled:
        value, source = choice, CHOSEN
    elif record is not None and (overruled or (
            setting.earlier == "shown" and record.in_force != setting.default)):
        value, source = record.in_force, LAST_RUN
    else:
        value, source = default_of(setting.name), DEFAULT_SOURCE
    aside = choice is not None and not replaced and value != choice
    return Value(value, source, chosen_at_ms=chosen_at if source == CHOSEN else None,
                 start_value=None if given is None else given.value,
                 held=value == setting.confirm or (
                     record is not None and record.first_on_ms is not None),
                 replaced=choice if replaced else None,
                 replaced_at_ms=chosen_at if replaced else None,
                 last_run=None if record is None or setting.earlier != "shown" or (
                     record.in_force == value) else record.in_force,
                 set_aside=choice if aside else None,
                 set_aside_at_ms=chosen_at if aside else None,
                 file=given.file if given is not None and source == given.said else None,
                 fixed=given.said if given is not None and given.fixed else None)


# What the folder remembers --------------------------------------------------------------
_REPAIR: Final = {
    PRIVACY_FILE: (
        "or write {\"keep\": false} into it: privacy data is off then, and what was kept stays "
        "hidden. Do not delete it: what was kept would be shown"),
    SETTINGS_FILE: (
        "or delete it: the models, keys and caps chosen in it are lost then, and those of the "
        "start count"),
}
"""What helps, beside a copy, when a file that remembers settings cannot be used."""


def _unusable(path: Path) -> QuoteMemError:
    return QuoteMemError("schema_invalid", f"{path} cannot be read. Put a copy of it back, "
                         + _REPAIR[path.name])


def _document(path: Path) -> dict[str, Any] | None:
    """The JSON object a private file of the folder holds; None without the file.

    Raises:
        QuoteMemError: ``schema_invalid``, with what helps, when it cannot be read;
            ``workspace_unsafe`` when it is not this user's alone.
    """
    if not (path.exists() or path.is_symlink()):
        return None
    try:
        content = read_private(path)
    except OSError as error:
        raise _unusable(path) from error
    try:
        raw: object = json.loads(content)
    except ValueError:
        # The parser's error carries the text of the file, which can hold a key.
        raise _unusable(path) from None
    if not isinstance(raw, dict):
        raise _unusable(path)
    return cast(dict[str, Any], raw)


def _read_record(setting: Setting, folder: Path) -> Record | None:
    """What ``folder`` remembers of the setting; None when it does not. A newer release can
    have written more (`Record.unknown`).

    Raises:
        QuoteMemError: ``schema_invalid``, naming the file, when it cannot be read.
    """
    return (_read_privacy if setting.kept_in == PRIVACY_FILE else _read_choice)(setting, folder)


def _write_record(setting: Setting, folder: Path, record: Record | None) -> None:
    """Let ``folder`` remember ``record``, or with None nothing, of the setting: one new file
    in place of the old one."""
    if setting.kept_in != PRIVACY_FILE:
        _write_choice(setting, folder, record)
    elif record is not None:
        _write_privacy(setting, folder, record)


def _choices(folder: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """`SETTINGS_FILE` of ``folder``, and what it remembers of each setting by its name.

    Raises:
        QuoteMemError: ``schema_invalid``, naming the file, when it cannot be read.
    """
    path = folder / SETTINGS_FILE
    document = _document(path)
    if document is None:
        return {}, {}
    held = document.get("settings")
    if not isinstance(held, dict) or not all(
            isinstance(entry, dict) for entry in cast(dict[str, object], held).values()):
        raise _unusable(path)
    return document, cast(dict[str, Any], held)


_CHOICE: Final = frozenset({"choice", "chosen_at_ms", "start"})
"""What `SETTINGS_FILE` holds of a setting in this release."""


def _read_choice(setting: Setting, folder: Path) -> Record | None:
    entry = cast(dict[str, Any] | None, _choices(folder)[1].get(setting.name))
    if entry is None:
        return None
    said, start, at = (entry.get(name) for name in ("choice", "start", "chosen_at_ms"))
    if setting.name == MODELS:
        said, start = (None if one is None else json.dumps(one, sort_keys=True)
                       for one in (said, start))
    choice = setting.read(said) if isinstance(said, str) else None
    unknown = {name: value for name, value in entry.items() if name not in _CHOICE
               or name == "choice" and value is not None and choice is None}
    return Record(choice or default_of(setting.name), choice,
                  chosen_at_ms=at if isinstance(at, int) else None,
                  start=start if isinstance(start, str) else None, unknown=unknown)


def _write_choice(setting: Setting, folder: Path, record: Record | None) -> None:
    document, held = _choices(folder)
    held = {name: entry for name, entry in held.items() if name != setting.name}
    if record is not None:
        choice, start = ((None if one is None else parts_of(one)) if setting.name == MODELS else one
                         for one in (record.choice, record.start))
        held[setting.name] = {"choice": choice, "chosen_at_ms": record.chosen_at_ms,
                              "start": start, **record.unknown}
    replace_private(folder / SETTINGS_FILE, (json.dumps(
        {"version": 1, **document, "settings": held}, sort_keys=True) + "\n").encode())


def _of_a_newer_release(folder: Path) -> Iterator[str]:
    """A note for each setting in `SETTINGS_FILE` that this release does not know."""
    for name in sorted(_choices(folder)[1]):
        setting = TABLE.get(name)
        if setting is None or setting.kept_in != SETTINGS_FILE:
            yield _unknown_entry(SETTINGS_FILE, name)


def _read_privacy(setting: Setting, folder: Path) -> Record | None:
    """An earlier release wrote the file once the folder kept something, with ``keep`` only,
    which counts as the choice."""
    path = folder / PRIVACY_FILE
    raw = _document(path)
    if raw is None:
        return None
    held: dict[str, Any] = {"first_on_ms": 0, **raw}
    keep = held.get("keep")
    if not isinstance(keep, bool) or any(
            not isinstance(held.get(name), str | None) for name in ("choice", "start")):
        raise _unusable(path)
    in_force = KEEP if keep else OFF
    words = {name: word for name in ("choice", "start")
             if (word := held.get(name)) in setting.values.words}
    times = {name: value for name in ("chosen_at_ms", "first_on_ms", "last_on_ms")
             if isinstance(value := held.get(name), int)}
    unknown = {name: value for name, value in held.items() if name not in _ENTRIES
               or name in ("choice", "start") and value is not None and name not in words}
    return Record(in_force, words.get("choice") if "choice" in held else in_force,
                  start=words.get("start"), unknown=unknown, **times)


_ENTRIES: Final = frozenset({"version", "keep", "choice", "start", "chosen_at_ms",
                             "first_on_ms", "last_on_ms"})
"""What the file holds in this release."""


def _write_privacy(setting: Setting, folder: Path, record: Record) -> None:
    replace_private(folder / cast(str, setting.kept_in), (json.dumps({
        "version": 2, "keep": record.in_force == KEEP, "choice": record.choice,
        "start": record.start, "chosen_at_ms": record.chosen_at_ms,
        "first_on_ms": record.first_on_ms, "last_on_ms": record.last_on_ms, **record.unknown,
    }, sort_keys=True) + "\n").encode())


def _not_known(setting: Setting, record: Record | None) -> Iterator[str]:
    """A note for each entry of the setting that this release does not know."""
    for name in () if record is None else sorted(record.unknown):
        yield _unknown_entry(cast(str, setting.kept_in), name,
                             "" if setting.kept_in == PRIVACY_FILE else setting.name + ".")


def _unknown_entry(file: str, name: str, of: str = "") -> str:
    shown = f"\"{of}{name}\"" if _ENTRY.fullmatch(name) else "an entry"
    return (f"{file} in the data folder holds {shown} of a newer release, which this one does "
            "not know. It stays there and does nothing.")


def _without(unknown: Mapping[str, object], *entries: str) -> Mapping[str, object]:
    """What the file holds that this release does not know, once ``entries`` are written anew."""
    return {name: value for name, value in unknown.items() if name not in entries}


def _next_record(setting: Setting, record: Record | None, wanted: Record, now: int,
                 ) -> Record | None:
    """The record after ``wanted`` (its value, choice and last start value), with the times;
    None when there is nothing to remember: a folder where nobody chose, no start named a value
    and the confirmed value was never in force gets no file. A setting that hides nothing is
    remembered only while a choice of it stands."""
    if setting.kept_in != PRIVACY_FILE:
        return None if wanted.choice is None and "choice" not in wanted.unknown else Record(
            wanted.choice or default_of(setting.name), wanted.choice, wanted.chosen_at_ms,
            wanted.start, unknown=wanted.unknown)
    kept = setting.confirm
    if record is None and wanted.choice is None and wanted.start is None and (
            wanted.in_force != kept):
        return None
    held = record or wanted
    if record is not None and (record.in_force, record.choice, record.chosen_at_ms,
                               record.start, record.unknown) == (
            wanted.in_force, wanted.choice, wanted.chosen_at_ms, wanted.start, wanted.unknown):
        return record
    on = wanted.in_force == kept
    was_on = record is not None and record.in_force == kept
    first = held.first_on_ms
    return replace(wanted, first_on_ms=now if first is None and on else first,
                   last_on_ms=now if on or was_on else held.last_on_ms)


# The owner ------------------------------------------------------------------------------
type Prepare = Callable[[str], None]
type After = Callable[[Snapshot], None]
type Rule = Callable[[Snapshot], QuoteMemError | None]


@dataclass
class _Follow:
    prepare: Prepare
    after: After


@contextmanager
def _written(so: str) -> Iterator[None]:
    """The writes of a start or a change: a failure names the settings and what follows,
    ``so``, not the store."""
    try:
        yield
    except OSError as error:
        raise QuoteMemError(UNSAVED, (
            "The settings could not be saved in the data directory "
            f"({error.strerror or type(error).__name__}), so {so}. Check its permissions and "
            "its free space")) from error


@dataclass
class Settings:
    """The settings of one service, or of a stopped store for the command line (module
    docstring). Build it with `open`.

    Attributes:
        folder: The data folder that remembers the switches.
        start: What the start says (`core.settings_table.read_start`).
        clock_ms: The time; the first revision comes from it, so an open page sees another
            revision after a restart.
        stopped: No service runs here (`resolve`), and a dropped choice leaves the last start
            value that was given, which the next start gives again.
        names: The settings it owns: all, or for a command that needs no other `SWITCHES`.
    """

    folder: Path
    start: Start
    clock_ms: Callable[[], int] = _now_ms
    stopped: bool = False
    names: Collection[str] = tuple(TABLE)
    _records: dict[str, Record | None] = field(default_factory=dict[str, Record | None])
    _follow: dict[str, _Follow] = field(default_factory=dict[str, _Follow])
    _rules: list[Rule] = field(default_factory=list[Rule])
    _newer: tuple[str, ...] = ()
    _turned: dict[str, int] = field(default_factory=dict[str, int])
    """The revision that came with the latest change of a switch in this run."""
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _now: Snapshot = field(default_factory=lambda: Snapshot(0, {}))

    @classmethod
    def open(cls, flags: Mapping[str, str | None], environment: Mapping[str, str],
             folder: Path, *, clock_ms: Callable[[], int] = _now_ms, stopped: bool = False,
             only: Collection[str] | None = None) -> Settings:
        """Check every value a start gives, or those of the settings in ``only``, and what the
        folder remembers. Writes nothing.

        Raises:
            QuoteMemError: ``schema_invalid`` for a value a setting does not have, or for a
                file of the folder that cannot be read.
        """
        return cls.of(read_start(flags, environment, only=only), folder, clock_ms=clock_ms,
                      stopped=stopped, only=only)

    @classmethod
    def of(cls, start: Start, folder: Path, *, clock_ms: Callable[[], int] = _now_ms,
           stopped: bool = False, only: Collection[str] | None = None) -> Settings:
        """As `open`, for a start that is read."""
        settings = cls(folder.expanduser(), start, clock_ms, stopped,
                       tuple(TABLE) if only is None else only)
        settings._records = settings._read()
        settings._now = Snapshot(clock_ms(), settings._resolved(), settings._said())
        return settings

    def now(self) -> Snapshot:
        """Every setting now, frozen."""
        return self._now

    def follow(self, name: str, *, prepare: Prepare = lambda _value: None,
               after: After = lambda _now: None) -> None:
        """Take part in the changes of a switch: ``prepare`` gets the value to come before it
        is saved, and its failure refuses the change; ``after`` gets the settings once it is
        in force."""
        self._follow[name] = _Follow(prepare, after)

    def require(self, rule: Rule) -> None:
        """Hold a rule between several settings: ``rule`` gets the settings as they would be,
        and what it answers refuses the start, or the change that would break it. A stopped store
        that breaks it already is not refused: a change is what repairs it.

        Raises:
            QuoteMemError: ``schema_invalid`` when a start breaks it.
        """
        self._rules.append(rule)
        if not self.stopped:
            self._started(self._now)

    def _refusal(self, now: Snapshot) -> QuoteMemError | None:
        return next((refused for rule in self._rules if (refused := rule(now)) is not None), None)

    def _started(self, now: Snapshot) -> None:
        if (refused := self._refusal(now)) is not None:
            raise QuoteMemError("schema_invalid", str(refused).partition(": ")[2])

    def made_with(self, values: Mapping[str, str]) -> None:
        """Take the values the folder was made with, for the settings the start does not name:
        one it names is the folder's own, or the start is refused
        (``agent.settings.store_provider_config``)."""
        with self._lock:
            held = {name: Value(value, FOLDER) for name, value in values.items()
                    if name not in self.start.given}
            self._now = replace(self._now, values={**self._now.values, **held})

    def _read(self) -> dict[str, Record | None]:
        kept = {name: TABLE[name] for name in self.names if TABLE[name].kept_in is not None}
        self._newer = tuple(_of_a_newer_release(self.folder)) if any(
            setting.kept_in == SETTINGS_FILE for setting in kept.values()) else ()
        return {name: _read_record(setting, self.folder) for name, setting in kept.items()}

    def _said(self) -> tuple[str, ...]:
        return (*self.start.notes, *(note for name, record in self._records.items()
                                     for note in _not_known(TABLE[name], record)), *self._newer)

    def _resolved(self) -> dict[str, Value]:
        locked = self.start.on(LOCK_SETTINGS)
        values: dict[str, Value] = {}
        for name in self.names:
            values.update(self._with_parts(name, resolve(
                TABLE[name], self._records.get(name), self.start.given.get(name), locked=locked,
                stopped=self.stopped)))
        return values

    def _with_parts(self, name: str, value: Value) -> dict[str, Value]:
        """The value of a setting by its name; with the models, that of each part as well."""
        if name != MODELS:
            return {} if name in PARTS and MODELS in self.names else {name: value}
        if value.source != CHOSEN:
            return {name: value, **{part: resolve(TABLE[part], None, self.start.given.get(part),
                                                  locked=False) for part in PARTS}}
        chosen = parts_of(value.value)
        return {name: value, **{
            part: Value(chosen[part], CHOSEN, chosen_at_ms=value.chosen_at_ms) if part in chosen
            else Value(default_of(part), DEFAULT_SOURCE) for part in PARTS}}

    def _held(self, name: str) -> bool:
        """Whether this run leaves what the folder remembers of a setting as it was."""
        return self._now.fixed(name) is not None

    def _prepare(self, name: str, value: str) -> None:
        if name in self._follow:
            self._follow[name].prepare(value)

    def commit_start(self, ready: Callable[[], None] = lambda: None) -> None:
        """Take the start's settings into the folder; called once the store is open and holds
        its lock, before the first message of the run.

        The folder is read again first: a command can have changed it since `open`. A choice
        made meanwhile is newer than the start value and counts. ``ready`` then does what the
        start needs under these settings; what the start changed is written last, so a start
        that fails before leaves the folder as it was.

        Raises:
            QuoteMemError: ``schema_invalid`` when a file cannot be read, and
                ``settings_not_saved`` when one cannot be written; the start fails.
        """
        with self._lock, _written(_NOT_STARTED):
            before, self._records = self._records, self._read()
            newer: dict[str, Record | None] = {}
            for name, record in self._records.items():
                given, then = self.start.given.get(name), before[name]
                if record is not None and given is not None and record.choice is not None and (
                        then is None or (then.choice, then.chosen_at_ms)
                        != (record.choice, record.chosen_at_ms)) and not self._held(name):
                    newer[name] = replace(record, start=TABLE[name].remembered(given.value))
            self._records.update(newer)
            # What the folder was made with (`made_with`) stays.
            values = {**self._now.values, **{
                name: value for name, value in self._resolved().items()
                if name in self._records or name in PARTS}}
            self._started(replace(self._now, values=values))
            for name in self._records:
                if values[name].value != self._now[name].value:
                    self._prepare(name, values[name].value)
            if values != self._now.values:
                revision = self._now.revision + 1
                self._turned.update({name: revision for name in self._records
                                     if values[name] != self._now[name]})
                self._now = Snapshot(revision, values, self._said())
        ready()
        with self._lock, _written(_NOT_STARTED):
            written = self._read()
            for name in self._records:
                setting, now = TABLE[name], self._now[name]
                record, given = self._records[name], self.start.given.get(name)
                held = record or Record(now.value)
                wanted = replace(held, in_force=now.value)
                if not self._held(name):
                    if now.replaced is not None:
                        wanted = replace(wanted, choice=None, chosen_at_ms=None)
                    if given is not None:
                        wanted = replace(wanted, start=setting.remembered(given.value),
                                         unknown=_without(wanted.unknown, "start"))
                self._save(name, setting, written[name], wanted)

    def _save(self, name: str, setting: Setting, record: Record | None,
              wanted: Record) -> None:
        after = _next_record(setting, record, wanted, self.clock_ms())
        if after != record:
            _write_record(setting, self.folder, after)
        self._records[name] = after

    def change(self, name: str, value: str | None, confirm: str | None = None, *,
               since: int | None = None) -> Changed:
        """Turn a switch, or drop the choice (``value`` None) so that the start value counts
        again, else the default. The change is saved before it acts; a failure up to there
        changes nothing. Once the folder holds it, it is in force, for the next start will use
        it: neither a failing flush nor what follows a change (the caches of what an answer
        shows, `follow`) can undo it.

        Args:
            since: The revision whose value the change was made from (a form that somebody
                filled, a test that took a while); the change is refused when the setting has
                changed after it.

        Raises:
            QuoteMemError: As `would_be`, and ``settings_not_saved``.
        """
        with self._lock, _written("nothing was changed"):
            setting, after, result, changed = self._wanted(name, value, confirm, since)
            self._prepare(name, result)
            flushed = True
            if after is not None or self._records[name] is not None:
                flushed = self._write(setting, after)
            self._records[name] = after
            self._now = Snapshot(self._now.revision + 1, changed.values, self._said())
            self._turned[name] = self._now.revision
            followed = self._followed(name, setting)
            return Changed(name, self._now, not (flushed and followed))

    def would_be(self, name: str, value: str | None, confirm: str | None = None, *,
                 since: int | None = None) -> Snapshot:
        """The settings after a `change`, which is refused here as there; changes nothing.

        Raises:
            QuoteMemError: ``invalid_request`` for a name the table does not have,
                ``not_a_switch``, ``settings_locked``, ``invalid_value``,
                ``confirm_needed`` when the resulting value must be confirmed,
                ``settings_changed`` (``since``), and what a rule (`require`) answers.
        """
        with self._lock:
            return self._wanted(name, value, confirm, since)[3]

    def _wanted(self, name: str, value: str | None, confirm: str | None, since: int | None,
                ) -> tuple[Setting, Record | None, str, Snapshot]:
        """The setting, its record after the change, the value then and every setting then."""
        setting = _switch(name)
        chosen = None if value is None else setting.read(value)
        if value is not None and chosen is None:
            raise QuoteMemError("invalid_value", f"{setting.label} is {setting.words}")
        self.refuse_locked(name)
        self.refuse_changed(name, since)
        given, record = self.start.given.get(name), self._records[name]
        behind = given.value if given is not None else (
            record.start if self.stopped and record is not None and setting.confirm else None)
        result = chosen or behind or setting.default
        if setting.confirm == result and confirm != result:
            raise QuoteMemError("confirm_needed",
                                f"{setting.label} {result} needs a confirmation")
        now = self.clock_ms()
        held = record or Record(result)
        after = _next_record(setting, record, replace(
            held, in_force=result, choice=chosen, chosen_at_ms=None if chosen is None else now,
            start=held.start if given is None else setting.remembered(given.value),
            unknown=_without(held.unknown, "choice")), now)
        changed = replace(self._now, values={**self._now.values, **self._with_parts(
            name, resolve(setting, after, given, locked=False))})
        if (refused := self._refusal(changed)) is not None and self._refusal(self._now) is None:
            raise refused
        return setting, after, result, changed

    def _write(self, setting: Setting, after: Record | None) -> bool:
        """Whether the folder also flushed what it now holds."""
        try:
            _write_record(setting, self.folder, after)
        except NotFlushed as error:
            service_log.fault(service_log.Place.SETTING_CHANGE, error, told=True)
            return False
        return True

    def forget(self, name: str) -> Changed:
        """Drop the choice for the next start and leave this run as it is: a setup wrote other
        start values, which count once the service starts with them.

        Raises:
            QuoteMemError: As `change`.
        """
        with self._lock, _written("nothing was changed"):
            setting = _switch(name)
            self.refuse_locked(name)
            record = self._records[name]
            if record is None or record.choice is None:
                return Changed(name, self._now)
            after = _next_record(setting, record, replace(
                record, choice=None, chosen_at_ms=None), self.clock_ms())
            flushed = self._write(setting, after)
            self._records[name] = after
            return Changed(name, self._now, not flushed)

    def let_go(self, name: str) -> None:
        """Forget that the confirmed value of a switch was ever in force: nothing that came in
        under it is left (``Value.held``).

        Raises:
            QuoteMemError: ``settings_changed`` while that value is in force, and
                ``settings_not_saved``.
        """
        with self._lock, _written("the folder still counts as one that kept something"):
            setting, record = _switch(name), self._records[name]
            if self._now[name].value == setting.confirm:
                raise QuoteMemError("settings_changed",
                                    f"{setting.label} is {setting.confirm}")
            if record is None or not self._now[name].held:
                return
            after = replace(record, first_on_ms=None, last_on_ms=None)
            self._write(setting, after)
            self._records[name] = after
            self._now = Snapshot(self._now.revision + 1, {
                **self._now.values, name: replace(self._now[name], held=False)}, self._said())

    def refuse_changed(self, name: str, since: int | None) -> None:
        """Refuse a change that was made from the value of an earlier revision.

        Raises:
            QuoteMemError: ``settings_changed``.
        """
        if since is not None and self._turned.get(name, 0) > since:
            raise QuoteMemError("settings_changed", f"The {TABLE[name].label} changed meanwhile. "
                                                    "Look at them again, then change them")

    def refuse_locked(self, name: str = LOCK_SETTINGS) -> None:
        """Refuse a change of the switch ``name``, or of anything, while the settings are locked.

        Raises:
            QuoteMemError: ``settings_locked``.
        """
        if self._now.locked:
            raise QuoteMemError("settings_locked", "The settings are locked by "
                                f"{self._now[LOCK_SETTINGS].source}; whoever starts the "
                                "service can change them there")
        if (fixed := self._now.fixed(name)) is not None:
            raise QuoteMemError("settings_locked", f"The {TABLE[name].label} come from the program "
                                f"that starts the service ({fixed}); change them there")

    def _followed(self, name: str, setting: Setting) -> bool:
        done = True
        try:
            if setting.earlier == "shown":
                privacy_epoch.advance()
        except Exception as error:  # noqa: BLE001 - the change holds; the answer says it failed
            service_log.fault(service_log.Place.SETTING_CHANGE, error, told=True)
            done = False
        try:
            if name in self._follow:
                self._follow[name].after(self._now)
        except Exception as error:  # noqa: BLE001 - as above
            service_log.fault(service_log.Place.SETTING_CHANGE, error, told=True)
            done = False
        return done


def _switch(name: str) -> Setting:
    """The setting of this name, which can be changed.

    Raises:
        QuoteMemError: ``invalid_request`` for a name the table does not have, and
            ``not_a_switch``.
    """
    setting = TABLE.get(name)
    if setting is None:
        raise QuoteMemError("invalid_request", "There is no setting of this name. These can be "
                            "changed: " + ", ".join(
                                known for known, one in TABLE.items() if one.kind == "switch"))
    if setting.part_of is not None:
        raise QuoteMemError("not_a_switch", f"{setting.label} is one of the {setting.part_of}, "
                            "which are changed together on the console's Settings page")
    if setting.kind != "switch":
        when = ("fixed when the data folder is made" if setting.kind == "folder"
                else "given when the service starts")
        raise QuoteMemError("not_a_switch",
                            f"{setting.label} is {when} ({' or '.join(setting.said)})")
    return setting


def of_folder(folder: Path, environment: Mapping[str, str],
              flags: Mapping[str, str | None] | None = None) -> Snapshot:
    """Privacy data and the lock as a command on the stopped store in ``folder`` follows them
    (module docstring): it calls no model, so the other switches are not read. Writes nothing.
    Raises as `Settings.open`."""
    return Settings.open(flags or {}, environment, folder, stopped=True,
                         only=(PRIVACY_DATA, LOCK_SETTINGS)).now()


def carry(source: Path | None, folder: Path, flags: Mapping[str, str | None],
          environment: Mapping[str, str], *, holds: bool = False) -> Snapshot:
    """Let the new ``folder`` remember of the switches what ``source`` does (None: nothing is
    known), then take these flags and variables as a start there would; the settings it has
    then. A flag counts before the choice that ``source`` remembers, which is dropped, and one
    that names another value than the confirmed one also drops that this was ever in force:
    whoever makes the folder leaves out what it held. With ``holds`` the folder is given
    something that the confirmed value alone lets in.

    Raises:
        QuoteMemError: As `Settings.open` and `Settings.commit_start`.
    """
    named = read_start(flags, {}, only=SWITCHES).given
    for name, setting in TABLE.items():
        if setting.kept_in is None:
            continue
        record = None if source is None else _read_record(setting, source)
        if name in named:
            record = None if record is None or named[name].value != setting.confirm else (
                replace(record, choice=None, chosen_at_ms=None, start=None,
                        unknown=_without(record.unknown, "choice", "start")))
        if holds and setting.confirm and (record is None or record.first_on_ms is None):
            record = replace(record or Record(setting.default), first_on_ms=0)
        if record is not None:
            _write_record(setting, folder, record)
    settings = Settings.open(flags, environment, folder, stopped=True, only=SWITCHES)
    settings.commit_start()
    return settings.now()


def of_start(start: Start, names: Collection[str]) -> Snapshot:
    """The settings ``names`` of a program that keeps no folder of ours, with the start's
    notes."""
    return Snapshot(0, {name: Value(start[name], DEFAULT_SOURCE) if (
        given := start.given.get(name)) is None else Value(
            given.value, given.said, file=given.file) for name in names}, start.notes)


FORGET_SETTINGS: Final = (UNATTENDED, "forget_tie", "forget_whole_threshold", "forget_thinking")
_active = of_start(Start(), FORGET_SETTINGS)


def active() -> Snapshot:
    """The forget settings of the running service, shared by its workers."""
    return _active


@contextmanager
def use(snapshot: Snapshot) -> Iterator[None]:
    """Keep the process's start values in force until the last worker drains."""
    global _active
    before = _active
    values = MappingProxyType({name: snapshot[name] for name in FORGET_SETTINGS})
    _active = Snapshot(snapshot.revision, values)
    try:
        yield
    finally:
        _active = before


if __name__ == "__main__":
    if sys.argv[1:] != ["--table"]:
        sys.exit("usage: python -m quotemem.core.settings --table")
    sys.stdout.write(documented())
