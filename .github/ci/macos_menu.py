"""Check the Finder launch path of a copy of the app from a mounted DMG."""

import ctypes as c
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle_smoke as smoke  # noqa: E402
import server_smoke  # noqa: E402


def menu(pid: int) -> bool:
    """Read only this tray host. Never prompt for Accessibility permission."""
    ax = c.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    if not ax.AXIsProcessTrusted():
        return False
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = c.c_void_p

    def bind(lib: c.CDLL, name: str, result: Any, *args: Any) -> Any:
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    string = bind(cf, "CFStringCreateWithCString", ptr, ptr, c.c_char_p, c.c_uint)
    copy = bind(ax, "AXUIElementCopyAttributeValue", c.c_int, ptr, ptr, ptr)
    count = bind(cf, "CFArrayGetCount", c.c_long, ptr)
    at = bind(cf, "CFArrayGetValueAtIndex", ptr, ptr, c.c_long)
    convert = bind(cf, "CFStringGetCString", c.c_bool, ptr, ptr, c.c_long, c.c_uint)
    utf8 = 0x08000100

    def key(name: str) -> Any:
        return string(None, name.encode(), utf8)

    def attr(el: Any, name: str) -> Any:
        value = ptr()
        if el and copy(el, key(name), c.byref(value)) == 0:
            return value.value
        return None

    def text(el: Any, name: str) -> str:
        value = attr(el, name)
        buf = c.create_string_buffer(512)
        return buf.value.decode() if value and convert(value, buf, len(buf), utf8) else ""

    def walk(el: Any, depth: int = 0) -> list[Any]:
        children = attr(el, "AXChildren") if depth < 4 else None
        nodes = [el]
        if children:
            for i in range(count(children)):
                nodes.extend(walk(at(children, i), depth + 1))
        return nodes

    app = bind(ax, "AXUIElementCreateApplication", ptr, c.c_int)(pid)
    bar = attr(app, "AXExtrasMenuBar")
    (icon,) = [e for e in walk(bar) if text(e, "AXRole") == "AXMenuBarItem"]
    bind(ax, "AXUIElementSetMessagingTimeout", c.c_int, ptr, c.c_float)(icon, 1)
    # A press can time out while the menu is open. Read the actual items.
    bind(ax, "AXUIElementPerformAction", c.c_int, ptr, ptr)(icon, key("AXPress"))
    time.sleep(0.4)
    titles = {text(e, "AXTitle") for e in walk(bar) if text(e, "AXRole") == "AXMenuItem"}
    if not {"Open QuoteMem", "Stop memory service"} <= titles:
        raise RuntimeError("the menu did not answer")
    return True


def launch(app: Path, work: Path, stub: int) -> bool:
    home, data = work / "home", work / "data"
    for folder in (home, data, data / "console", work / "tmp", work / "bin"):
        folder.mkdir(mode=0o700)
    (data / "console/tray-welcome").touch()
    port = smoke.free_port()
    if min(port, stub) < 1024 or 8765 in (port, stub):
        raise RuntimeError("expected private high ports")
    url = f"http://127.0.0.1:{port}"
    endpoint = f"http://127.0.0.1:{stub}/v1"
    env = dict(HOME=str(home), USERPROFILE=str(home), CFFIXED_USER_HOME=str(home),
               PATH=f"{work}/bin:/usr/bin:/bin:/usr/sbin:/sbin", TMPDIR=f"{work}/tmp/",
               QUOTEMEM_DATA_DIR=str(data), QUOTEMEM_URL=url, QUOTEMEM_AUTO="0",
               QUOTEMEM_TRAY="on", QUOTEMEM_LANG="en", QUOTEMEM_USER_ID="tray-only",
               NO_PROXY="127.0.0.1,localhost", LANG="en_US.UTF-8")
    bundle = smoke.Bundle(app / "Contents/Resources")
    smoke.setup(bundle, env, home, endpoint, data)
    cfg = home / ".quotemem"
    (cfg / "env").write_text(f"QUOTEMEM_URL={url}\nQUOTEMEM_AUTO=0\nQUOTEMEM_USER_ID=tray-only\n")
    settings = cfg / "service.env"
    settings.write_text(settings.read_text().replace("TRAY=off", "TRAY=on") +
                        "QUOTEMEM_LANG=en\n"
                        f"QUOTEMEM_USER_ID=tray-only\nCFFIXED_USER_HOME={home}\n")
    browser = work / "bin/open"
    browser.write_text('#!/bin/sh\ncase "$*" in *"$QUOTEMEM_URL/console/"*) '
                       'touch "$HOME/handled";; *) exit 1;; esac\n')
    browser.chmod(0o700)
    args = [arg for k, v in env.items() for arg in ("--env", f"{k}={v}")]
    try:
        subprocess.run(["/usr/bin/open", "-n", "-W", *args, app],
                       env=env, check=True, timeout=100)
        time.sleep(3)
        pid = int(smoke.lock_of(home)["pid"])
        service = subprocess.check_output(["ps", "-ww", "-p", str(pid), "-o", "args="], text=True)
        if str(app) not in service or smoke.ready(port) != 200 or not (home / "handled").exists():
            raise RuntimeError("missing private service or console handoff")
        children = subprocess.check_output(["ps", "-axww", "-o", "pid,ppid,args"], text=True)
        (tray,) = [int(row.split()[0]) for row in children.splitlines()
                   if str(app) in row and "macos.js" in row and row.split()[1] == str(pid)]
        if len(sys.argv) == 3 and sys.argv[2] == "--manual":
            print(f"Check the QuoteMem icon for this test, port {port}.")
            prompt = "Does its menu show Open QuoteMem and Stop memory service? [yes/no] "
            answer = input(prompt)
            if answer.strip() != "yes":
                raise RuntimeError("manual menu check failed")
            return True
        return menu(tray)
    finally:
        if smoke.lock_of(home):
            code, output = smoke.run([bundle.node, bundle.cli, "stop"], env)
            if code != 0:
                raise RuntimeError(f"could not stop the private service ({output[-6000:]!r})")
        if smoke.settled(bundle.tree):
            raise RuntimeError("bundle processes remain")


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        app = work / "QuoteMem.app"
        subprocess.run(["ditto", sys.argv[1], app], check=True)
        with ThreadingHTTPServer(("127.0.0.1", 0), server_smoke.StubProvider) as stub:
            threading.Thread(target=stub.serve_forever, daemon=True).start()
            try:
                answered = launch(app, work, stub.server_port)
            finally:
                stub.shutdown()
    if answered:
        print("MAC_MENU_OK LaunchServices, console handoff and menu commands")
    else:
        print("::warning::MAC_MENU_MANUAL Accessibility unavailable. Check the DMG before release.")
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise SystemExit(2)


if __name__ == "__main__":
    main()
