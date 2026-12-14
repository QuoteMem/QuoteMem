"""What can remain outside the active photo vault after a forget."""

from __future__ import annotations

from pathlib import Path
from string import ascii_lowercase, digits
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from quotemem.cloud.service import CloudService

EXPORTED: Final = Path("console") / "photos-exported"
"""An empty marker. No journal path, photo id or contents are kept."""


_ALBUM_CHARS = frozenset(ascii_lowercase + digits + "_")
_KEPT = "kept"


def copy_notice(directory: object, cloud: CloudService | None) -> dict[str, str]:
    """Describe only copies this folder can have, without opening any of them."""
    if not isinstance(directory, str):
        return {}
    folder = Path(directory).expanduser()
    lines: list[str] = []
    for saved in sorted((folder / "console").glob("photos-set-aside-*")):
        # Names from tempfile.mkdtemp only. Keep machine paths and arbitrary
        # filenames out of the agent's answer.
        suffix = saved.name.removeprefix("photos-set-aside-")
        if not (len(suffix) == 8 and _ALBUM_CHARS.issuperset(suffix)
                and not saved.is_symlink() and saved.is_dir()):
            continue
        lines.append(f"Forgetting cannot reach the album set aside in console/{saved.name} "
                     f"in your data folder. After recovery, remove it with "
                     f"quotemem doctor --delete-album {saved.name} --yes.")
    copies: list[str] = []
    if (folder / EXPORTED).is_file() or (folder / "rebuild/journal.jsonl.photos").is_file():
        copies.append("earlier exports")
    if cloud is not None:
        with cloud.lock:
            state = cloud.state
            if state and (state.head or state.copy or state.last_success_ms is not None
                          or state.pending_delete or state.rotation
                          or any(row.get("kind") == _KEPT for row in state.receipts)):
                copies.append("the encrypted cloud copy")
    if copies:
        lines.append("Photos may still be in " + " and ".join(copies) + ".")
    return {"photo_notice": " ".join(lines)} if lines else {}
