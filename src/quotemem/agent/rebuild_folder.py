"""What a rebuild takes along of the folder it is made from, and what it leaves there, in words.

A new folder is made from what the user said and asked to forget (``agent.journal``). What
nobody names on the command line stays as the old folder has it. The plan of a rebuild says
both lists before anything is sent (`goes_along`), so nobody deletes an old folder for a new one
that lacks something. Every file of a data folder is in one of the tables here; one that is not
is named in the plan as it is.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from quotemem.agent.address import RECORD_FILE
from quotemem.agent.chat_folder import CHATS_DIR
from quotemem.agent.console.clients import CLIENTS_FILE
from quotemem.agent.export import ExportResult
from quotemem.agent.history_import import IMPORTS_FILE
from quotemem.agent.journal import Forget, JournalAddV1, ReplayEntry
from quotemem.agent.journal_key import KEY_FILE_NAME
from quotemem.agent.photo_copies import EXPORTED
from quotemem.agent.photos import PHOTOS_FILE
from quotemem.agent.place_models.jobs import WORK_DIR
from quotemem.agent.place_models.vault import MODELS_FILE
from quotemem.agent.privacy import REMOVAL_FILE
from quotemem.agent.secret_registry import REGISTRY_FILE
from quotemem.agent.sources import SOURCES_FILE
from quotemem.agent.spend import SPEND_FILE
from quotemem.agent.tray.controller import WELCOME_MARKER
from quotemem.agent.users import MAIN_USER_FILE, dataset_name
from quotemem.agent.utterances import UTTERANCES_FILE
from quotemem.cloud.state import CLOUD_DIR
from quotemem.core.platform_files import sqlite_uri
from quotemem.core.service_log import LOG_FOLDER
from quotemem.core.settings import PRIVACY_FILE, SETTINGS_FILE
from quotemem.ingestion.early_parts import FUSE_FILE

CONSOLE: Final = UTTERANCES_FILE.parent.name
LEFT: Final[Mapping[str, str]] = {
    "token": "The access token. The new folder makes its own: give it to each tool that was "
             "given the old one.",
    KEY_FILE_NAME: "The key of the journals this folder exported. They open with it alone.",
    SPEND_FILE: "What was spent under a limit. The count starts at 0.",
    REMOVAL_FILE: "A removal of kept privacy data that is not finished. No rebuild begins "
                  "before its end.",
    LOG_FOLDER: "The log of the service.",
    CLOUD_DIR: "The cloud copy. It starts off: turn the old one off and set up a new one.",
    "phone": "The phones that may open the page.",
    "places": "The places on this computer. Get them again.",
    "engines": "The program that makes 3D places. Get it again.",
    MODELS_FILE.as_posix(): "The 3D places made from photos.",
    SOURCES_FILE.as_posix(): "Which tool saved each memory.",
    IMPORTS_FILE.as_posix(): "The list of past imports.",
    CHATS_DIR.as_posix(): "Chat files that wait for their import. Let it end before you "
                          "rebuild, or import them again.",
    CLIENTS_FILE.as_posix(): "The list of connected tools. It fills again as they are used.",
    f"{CONSOLE}/photos-set-aside": "Photos that were set aside because their file was damaged.",
}
"""What of a data folder stays there, by its path, and how the plan says so."""
TAKEN: Final = frozenset({
    "workspace", PRIVACY_FILE, SETTINGS_FILE, MAIN_USER_FILE, CONSOLE, PHOTOS_FILE.as_posix(),
    # What a folder makes for itself as it runs, from the rest.
    "agent.json", "calibration.json", "rebuild", RECORD_FILE, FUSE_FILE,
    REGISTRY_FILE, UTTERANCES_FILE.as_posix(), EXPORTED.as_posix(), WORK_DIR.as_posix(),
    f"{CONSOLE}/{WELCOME_MARKER}", f"{CONSOLE}/photos-pending",
})
"""What goes along or is made again."""
_JOURNALS: Final = ("-wal", "-shm", "-journal")


def _count(number: int, one: str) -> str:
    return f"{number} {one if number == 1 else one + 's'}"


def _known(name: str) -> str:
    """The entry a file belongs to: its own name, or the one it is written for."""
    for suffix in _JOURNALS:
        name = name.removesuffix(suffix)
    for one in ("photos-set-aside", "photos-pending"):
        if name.startswith(f"{CONSOLE}/{one}-"):
            return f"{CONSOLE}/{one}"
    return name


def entries_of(folder: Path) -> list[str]:
    """What a data folder and its console folder hold, by the entries of the tables here. A
    folder with nothing in it is none."""
    names: set[str] = set()
    for inside in (folder, folder / CONSOLE):
        if inside.is_dir():
            names.update(_known(path.relative_to(folder).as_posix()) for path in inside.iterdir()
                         if path.is_symlink() or not path.is_dir() or any(path.iterdir()))
    return sorted(names)


def left_behind(folder: Path) -> list[str]:
    """What of the files in ``folder`` a rebuild does not take along, in words."""
    there = entries_of(folder)
    said = [LEFT[name] for name in LEFT if name in there]
    if other := [name for name in there if name not in LEFT and name not in TAKEN]:
        said.append(f"What this release does not know: {', '.join(other)}.")
    return said


def _marked(folder: Path) -> int:
    """How many forgotten passwords, keys and numbers the folder still knows."""
    path = folder / REGISTRY_FILE
    if not path.is_file():
        return 0
    with closing(sqlite3.connect(sqlite_uri(path, "mode=ro"), uri=True)) as connection:
        try:
            return connection.execute(
                "SELECT COUNT(*) FROM value WHERE mark_ms IS NOT NULL").fetchone()[0]
        except sqlite3.DatabaseError:
            return 0


@dataclass(frozen=True)
class GoesAlong:
    """What a plan says of the old folder: the sentences of what goes along and of what does
    not."""

    carried: list[str] = field(default_factory=list[str])
    left: list[str] = field(default_factory=list[str])


def goes_along(
    entries: Sequence[ReplayEntry], privacy: GoesAlong, *, folder: Path | None,
    exported: ExportResult | None = None, photos: bool = False, main_user: bool = False,
) -> GoesAlong:
    """What the plan of a rebuild says.

    Args:
        entries: The records that are sent again.
        privacy: What it says of the privacy data that was kept.
        folder: The old folder; None for a journal file.
        exported: What the export of ``folder`` wrote.
        photos: Whether a journal file has photos beside it.
        main_user: Whether the old folder names its main user.
    """
    messages = [message for entry in entries if isinstance(entry, JournalAddV1)
                for message in entry.messages]
    forgets = sum(len(entry.statements) for entry in entries if isinstance(entry, Forget))
    users = {entry.user_id for entry in entries}
    datasets = sum(dataset_name(user) is not None for user in users)
    carried, left = [*privacy.carried], [*privacy.left]
    if messages:
        whose = " and ".join(_count(number, name) for number, name in (
            (len(users) - datasets, "user"), (datasets, "dataset")) if number)
        carried.insert(0, f"{_count(len(messages), 'message')} of {whose}, with who said them, "
                          "when and in which conversation.")
        left.append("The memories themselves. They are made again from the messages: their "
                    "words and their number can differ, and their ids and the day they were "
                    "saved are new.")
    if forgets:
        carried.append(f"{_count(forgets, 'forgotten statement')}: what was forgotten stays "
                       "forgotten.")
    if undated := sum(message.timestamp is None for message in messages):
        left.append(f"The day of {_count(undated, 'message')} without a time. They count as "
                    "said on the day of the rebuild.")
    if exported is not None:
        if exported.photos or exported.models:
            carried.append(f"{_count(exported.photos, 'photo')} and "
                           f"{_count(exported.models, '3D model')}. Each goes to the one that "
                           "the same messages tell about; the end of the rebuild counts those "
                           "it could not place.")
        if exported.photos_left_out:
            left.append(f"{_count(exported.photos_left_out, 'photo')}, hidden or not checked "
                        "since the last change. Start the old folder for a minute, then "
                        "start again with a new --to.")
        if waiting := exported.skips.waiting_adds:
            left.append(f"{_count(waiting, 'saved request')} the service has not read yet. "
                        "Start the old folder until none waits, then start again with a new "
                        "--to.")
    elif photos:
        carried.append("The photos beside the journal. Each goes to the one that the same "
                       "messages tell about; the end of the rebuild counts those it could not "
                       "place.")
    if main_user:
        carried.append("The name of the main user.")
    if folder is None:
        left.append("The review, the privacy setting and the main user of the folder it was "
                    "exported from. A journal does not hold them.")
    else:
        if marked := _marked(folder):
            left.append(f"The characters of {_count(marked, 'forgotten value')}, such as a "
                        "password. The new folder knows what was forgotten, not its value.")
        left.extend(left_behind(folder))
    return GoesAlong(carried, left)
