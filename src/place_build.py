"""Include the pinned Parallel City map in both Python distributions."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import tempfile
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

if TYPE_CHECKING:
    # Hatchling lives in the isolated build environment.
    class BuildHookInterface:
        root: str
        target_name: str
else:
    from hatchling.builders.hooks.plugin.interface import BuildHookInterface

MAP = "quotemem/agent/places/preset.zip"


def verify(source: BinaryIO, pin: dict[str, Any], output: BinaryIO | None = None) -> None:
    """Check the release bytes while copying at most the pinned length."""
    digest = hashlib.sha256()
    left = int(pin["size"])
    while data := source.read(min(256 * 1024, left + 1)):
        left -= len(data)
        if left < 0:
            break
        digest.update(data)
        if output is not None:
            output.write(data)
    if left or digest.hexdigest() != pin["sha256"]:
        raise ValueError("Parallel City map size or SHA-256 differs from preset.json")


class PlaceBuild(BuildHookInterface):
    """Build the wheel from an sdist without making another request."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        embedded = Path(self.root, "src", MAP)
        pin = json.loads(embedded.with_suffix(".json").read_bytes())
        if embedded.is_file():
            with embedded.open("rb") as source:
                verify(source, pin)
            return
        # An isolated build can be supplied the same release file by its caller.
        supplied = os.environ.get("QUOTEMEM_PLACE_ARCHIVE")
        if supplied:
            path = Path(supplied).resolve()
            with path.open("rb") as source:
                verify(source, pin)
        else:
            self._stage = tempfile.TemporaryDirectory()
            path = Path(self._stage.name, "preset.zip")
            try:
                with urllib.request.urlopen(pin["url"], timeout=60) as reply, path.open("xb") as f:
                    verify(reply, pin, f)
            except (OSError, http.client.HTTPException) as error:
                self._stage.cleanup()
                raise RuntimeError(
                    f"Cannot download the required Parallel City map from {pin['url']}. "
                    "Connect to GitHub or set QUOTEMEM_PLACE_ARCHIVE to the verified ZIP."
                ) from error
            except ValueError:
                self._stage.cleanup()
                raise
        target = MAP if self.target_name == "wheel" else "src/" + MAP
        build_data["force_include"][str(path)] = target

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        if hasattr(self, "_stage"):
            self._stage.cleanup()
