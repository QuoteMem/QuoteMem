"""Exercise the release packer on the extension in this checkout."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from gemini import build, check

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "integrations/gemini-cli"
VERSION: str = json.loads((ROOT / "package.json").read_bytes())["version"]


class GeminiRelease(unittest.TestCase):
    def test_all_platforms_get_the_complete_extension_at_the_root(self) -> None:
        with TemporaryDirectory() as folder:
            dist = Path(folder)
            build(SOURCE, dist, VERSION)
            self.assertEqual(
                {file.name for file in dist.iterdir()},
                {f"{os}.quotemem-{VERSION}.zip" for os in ("darwin", "linux", "win32")},
            )
            self.assertEqual(len({file.read_bytes() for file in dist.iterdir()}), 1)
            with ZipFile(next(dist.iterdir())) as package:
                self.assertIn("gemini-extension.json", package.namelist())
                self.assertIn("hooks/hooks.json", package.namelist())
                self.assertIn("core/index.mjs", package.namelist())
                tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=SOURCE)
                self.assertCountEqual(package.namelist(), tracked.decode().split("\0")[:-1])
                for name in package.namelist():
                    self.assertEqual(package.read(name), (SOURCE / name).read_bytes(), name)

    def test_wrong_tag_and_interrupted_or_incomplete_archives_fail(self) -> None:
        with TemporaryDirectory() as folder:
            dist = Path(folder)
            with self.assertRaisesRegex(ValueError, "must contain"):
                build(SOURCE, dist, VERSION + ".1")
            archive = next(dist.iterdir())
            with ZipFile(archive) as package:
                files = {name: package.read(name) for name in package.namelist()}
            files.pop("mcp.mjs")
            with ZipFile(archive, "w") as package:
                for name, data in files.items():
                    package.writestr(name, data)
            with self.assertRaisesRegex(ValueError, "Missing Gemini"):
                check(archive, VERSION, files)
            archive.write_bytes(archive.read_bytes()[:-20])
            with self.assertRaises(BadZipFile):
                check(archive, VERSION, files)
            with ZipFile(archive, "w") as package:
                package.writestr("gemini-extension.json", files["gemini-extension.json"])
            with self.assertRaisesRegex(ValueError, "differs"):
                check(archive, VERSION, files)
