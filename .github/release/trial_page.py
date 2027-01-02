"""Build the website's trial page: Parallel City with the sample memories, without a service.

``python trial_page.py OUT`` reads the quotemem package the running Python has. It opens the
package's sample in a folder of its own, keeps what the sample's service answers (``trial.json``,
see ``trial.js`` beside this file), and writes to OUT (which must not exist) the page, its files
at one address per set of files, and the places the package carries, at full size and for a phone.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
from typing import Any

from trial_places import for_phone

from quotemem.agent.console import versioned

PAGE = "universe/index.html"
TITLE = "<title>QuoteMem · {}</title>"
ABOUT = """
  <meta name="description" content="Parallel City with QuoteMem's sample memories, in your \
browser. Nothing to install.">"""
_OUTSIDE = re.compile(rb"""["'(](?:\.\./)((?:[\w-]+\.)+(?:js|css|svg|png))\b""")
_LINK = re.compile(r"http://127\.0\.0\.1:(\d+)/console/\S*code=(\S+)")

Ask = Callable[..., Any]


@contextmanager
def sample() -> Iterator[Ask]:
    """The sample's service, asked as its page asks it."""
    with tempfile.TemporaryDirectory(prefix="quotemem-trial-") as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith("QUOTEMEM")}
        env |= {"HOME": home, "USERPROFILE": home, "PYTHONUTF8": "1"}
        service = subprocess.Popen(
            [sys.executable, "-m", "quotemem", "sample", "--no-window",
             "--data-dir", str(Path(home, "sample"))],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        try:
            assert service.stdout is not None
            link = next(filter(None, map(_LINK.search, service.stdout)), None)
            if link is None:
                raise SystemExit("the sample did not open")
            threading.Thread(target=service.stdout.read, daemon=True).start()
            web = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            head = {"Content-Type": "application/json"}

            def ask(route: str, body: dict[str, Any] | None = None) -> Any:
                data = None if body is None else json.dumps(body).encode()
                address = f"http://127.0.0.1:{link[1]}/console/api/{route}"
                with web.open(urllib.request.Request(address, data, head), timeout=60) as answer:
                    return json.load(answer)

            head["x-quotemem-console"] = ask("session", {"code": link[2]})["key"]
            yield ask
            ask("demo", {"action": "exit"})
            service.wait(60)
        finally:
            service.kill()  # only what an error left running
            service.wait(60)


def answers(ask: Ask) -> dict[str, Any]:
    """Every answer the page can ask for, by its name in ``trial.js``."""
    kept: dict[str, Any] = {}

    def keep(route: str, body: dict[str, Any] | None = None) -> Any:
        name = route if body is None else f"{route} " + json.dumps(
            body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        kept[name] = ask(route, body)
        return kept[name]

    users = keep("users")
    del users["demo"]
    user = {"user_id": users["default_user_id"]}
    graph = keep("graph", {"schema_version": 1, **user})
    keep("graph_mark", {"schema_version": 1, **user})
    for place in keep("places")["places"]:
        keep("place-models", {"place": place["id"], **user})
    for memory in graph["memories"]:
        keep("neighbourhood", {"memory_id": memory["memory_id"], **user})
    visitors = [{}, {"picks": False}, {"for": "user"}]
    visitors += [{"for": entity["entity_id"]} for entity in graph["entities"]
                 if entity["entity_type"] in ("person", "pet")]
    for visitor in visitors:
        keep("shop", visitor | user)
        keep("shop", visitor | user | {"check": True})
    return kept


def page_files() -> dict[str, bytes]:
    """The page's own files, and those it takes from the console around it."""
    static = files("quotemem.agent.console").joinpath("static")
    inside = {f"universe/{entry.name}": entry.read_bytes()
              for entry in static.joinpath("universe").iterdir() if entry.is_file()}
    audio = static.joinpath("universe", "audio")
    inside |= {f"universe/audio/{entry.name}": entry.read_bytes()
               for entry in audio.iterdir() if entry.is_file()}
    asked = {match.decode() for name, data in inside.items()
             if name.endswith((".html", ".js", ".css")) for match in _OUTSIDE.findall(data)}
    return inside | {name: path.read_bytes() for name in sorted(asked)
                     if (path := static.joinpath(name)).is_file()}


def trial_files(kept: dict[str, Any]) -> tuple[bytes, dict[str, bytes]]:
    """The page, and the files it names, with the answers kept for it."""
    static = page_files()
    static["universe/trial.json"] = json.dumps(
        kept, ensure_ascii=False, separators=(",", ":")).encode()
    static["universe/trial.js"] = Path(__file__).with_name("trial.js").read_bytes()
    page = static.pop(PAGE)
    for before, after in ((TITLE.format("Memory console").encode(),
                           (TITLE.format("Parallel City") + ABOUT).encode()),
                          (b"<html ", b"<html data-demo "),
                          (b"<script ", b'<script src="trial.js"></script>\n  <script ')):
        if before not in page:
            raise SystemExit("the universe's page has changed")
        page = page.replace(before, after, 1)
    page = versioned.versioned_page(PAGE, page, static, versioned.files_digest(static))
    return page.replace(versioned.ROOT.encode(), b""), static


def build(out: Path) -> None:
    with sample() as ask:
        page, static = trial_files(answers(ask))
    digest = versioned.files_digest(static)
    out.mkdir(parents=True)
    out.joinpath("index.html").write_bytes(page)
    for name, data in static.items():
        path = out / f"{versioned.PREFIX}{digest}" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with (files("quotemem.agent").joinpath("places", "preset.zip").open("rb") as packed,
          zipfile.ZipFile(packed) as places):
        found: dict[str, dict[str, bytes]] = {}
        for name in places.namelist():
            place, _, inside = name.partition("/")
            if posixpath.normpath(name) != name or place in ("", "..") or not inside:
                raise SystemExit(f"unexpected name in the places: {name}")
            found.setdefault(place, {})[inside] = places.read(name)
    for place, full in found.items():
        for size, entries in (("full", full), ("phone", for_phone(full))):
            for name, data in entries.items():
                path = out / "places" / size / place / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
