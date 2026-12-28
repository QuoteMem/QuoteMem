"""Desktop checksums belong to the verified npm package of the same release."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop import finalize, published

VERSION = "1.2.3"
WINDOWS = f"QuoteMem-{VERSION}-windows-x64.zip"
MAC = f"QuoteMem-{VERSION}-macos-arm64.dmg"
ASSETS = {
    WINDOWS: {"size": 20, "sha256": "e" * 64},
    MAC: {"size": 10, "sha256": "d" * 64},
}


def package(cli: bytes) -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/cli")
        info.mode, info.size = 0o755, len(cli)
        tar.addfile(info, io.BytesIO(cli))
    return data.getvalue()


class Desktop(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dist = Path(folder.name)
        self.npm = self.dist / f"quotemem-{VERSION}.tgz"
        self.npm.write_bytes(package(b"cli"))
        (self.dist / f"quotemem-{VERSION}-py3-none-any.whl").write_bytes(b"wheel")
        (self.dist / f"quotemem-{VERSION}.tar.gz").write_bytes(b"sdist")
        (self.dist / f"linux.quotemem-{VERSION}.zip").write_bytes(b"extension")
        self.built = sorted(file.name for file in self.dist.iterdir())
        self.seal()

    def seal(self) -> None:
        """The list the build job wrote before the desktop files existed."""
        (self.dist / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((self.dist / name).read_bytes()).hexdigest()}  {name}\n"
            for name in self.built))

    def test_only_manifest_is_added_and_every_file_keeps_its_line(self) -> None:
        finalize(self.dist, VERSION, ASSETS, None)
        with tarfile.open(self.npm) as tar:
            self.assertEqual(tar.getnames(), ["package/cli", "package/desktop.json"])
            self.assertEqual(tar.getmember("package/cli").mode, 0o755)
            cli = tar.extractfile("package/cli")
            manifest = tar.extractfile("package/desktop.json")
            assert cli and manifest
            self.assertEqual(cli.read(), b"cli")
            self.assertEqual(json.load(manifest), ASSETS)
        lines = (self.dist / "SHA256SUMS").read_text().splitlines()
        self.assertEqual([line[66:] for line in lines], [*self.built, WINDOWS, MAC])
        for line in lines:
            digest, name = line.split("  ")
            expected = (ASSETS[name]["sha256"] if name in ASSETS else
                        hashlib.sha256((self.dist / name).read_bytes()).hexdigest())
            self.assertEqual(digest, expected)

    def test_rerun_keeps_the_published_hashes_and_rejects_code_changes(self) -> None:
        finalize(self.dist, VERSION, ASSETS, None)
        original = self.npm.read_bytes()
        self.npm.write_bytes(package(b"cli"))
        self.seal()
        rebuilt = {**ASSETS, MAC: {"size": 12, "sha256": "a" * 64}}
        finalize(self.dist, VERSION, rebuilt, original)
        self.assertEqual(original, self.npm.read_bytes())
        self.npm.write_bytes(package(b"changed"))
        with self.assertRaisesRegex(ValueError, "differs"):
            finalize(self.dist, VERSION, ASSETS, original)

    def test_rejects_duplicate_missing_wrong_release_and_invalid_records(self) -> None:
        for bad in (
            {WINDOWS: ASSETS[WINDOWS]},
            {WINDOWS: ASSETS[WINDOWS], "other.dmg": ASSETS[MAC]},
            {**ASSETS, MAC: {"size": 12, "sha256": "z" * 64}},
            {**ASSETS, MAC: {"size": 2**30 + 1, "sha256": "d" * 64}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                finalize(self.dist, VERSION, bad, None)
        finalize(self.dist, VERSION, ASSETS, None)
        with self.assertRaisesRegex(ValueError, "desktop.json"):
            finalize(self.dist, VERSION, ASSETS, None)

    def test_registry_integrity_before_rerun(self) -> None:
        digest = base64.b64encode(hashlib.sha512(b"archive").digest()).decode()
        metadata = json.dumps({"dist": {"integrity": "sha512-" + digest}}).encode()
        for data in (b"archive", b"broken"):
            replies = [io.BytesIO(metadata), io.BytesIO(data)]
            with self.subTest(data=data), patch("urllib.request.urlopen", side_effect=replies):
                if data == b"archive":
                    self.assertEqual(published(VERSION), data)
                else:
                    with self.assertRaisesRegex(ValueError, "integrity"):
                        published(VERSION)
