"""Pack the tagged Gemini CLI extension under each platform prefix Gemini recognizes."""

from __future__ import annotations

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

PLATFORMS = ("darwin", "linux", "win32")


def check(archive: Path, version: str, files: dict[str, bytes]) -> None:
    with ZipFile(archive) as package:
        if package.namelist() != list(files) or any(
            package.read(name) != data for name, data in files.items()
        ):
            raise ValueError(f"{archive} differs from the extension folder")
        manifest = json.loads(package.read("gemini-extension.json"))
        if manifest["name"] != "quotemem" or manifest["version"] != version:
            raise ValueError(f"{archive} must contain quotemem {version}")
        if not package.read(manifest["contextFileName"]).strip():
            raise ValueError("Empty Gemini context")
        server = manifest["mcpServers"]["quotemem"]
        if (server["command"], server["args"], server["cwd"]) != (
            "node", ["${extensionPath}${/}mcp.mjs"], "${extensionPath}"
        ):
            raise ValueError("Invalid Gemini MCP launcher")
        hooks = json.loads(package.read("hooks/hooks.json"))["hooks"]
        for event, groups in hooks.items():
            command = f'node "${{extensionPath}}${{/}}quotemem-hook.mjs" gemini {event}'
            if groups[0]["hooks"][0]["command"] != command:
                raise ValueError(f"Invalid Gemini hook for {event}")
        if not hooks or not {"mcp.mjs", "quotemem-hook.mjs", "server.mjs"} <= files.keys():
            raise ValueError("Missing Gemini hooks or MCP server")


def build(source: Path, dist: Path, version: str) -> None:
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=source)
    files: dict[str, bytes] = {}
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        for name in tracked.decode().split("\0")[:-1]:
            path = source / name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Expected a regular file at {path}")
            files[name] = path.read_bytes()
            # Fixed timestamps keep a rebuild independent of checkout times.
            info = ZipInfo(name)
            info.external_attr = (0o100755 if path.stat().st_mode & 0o100 else 0o100644) << 16
            package.writestr(info, files[name], compress_type=ZIP_DEFLATED)
    for platform in PLATFORMS:
        archive = dist / f"{platform}.quotemem-{version}.zip"
        archive.write_bytes(buffer.getvalue())
        check(archive, version, files)


if __name__ == "__main__":
    build(Path("integrations/gemini-cli"), Path("dist"), sys.argv[1])
