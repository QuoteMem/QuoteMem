"""QuoteMem tray host for Linux and other desktops (``quotemem[tray]``).

A thin view started by the QuoteMem service (``python linux_host.py``): it shows the icon,
tooltip and menu the service sends and reports the chosen item. JSON lines, UTF-8, on
standard input (from the service) and standard output (to it); see
``quotemem.agent.tray.controller``. The host exits when its input closes.

The icon is shown in one of two ways:

- A StatusNotifierItem with a ``com.canonical.dbusmenu`` menu on the session D-Bus, spoken
  with jeepney (pure Python): KDE Plasma, GNOME with the AppIndicator extension (on by
  default in Ubuntu), Cinnamon, MATE, XFCE, LXQt, Budgie and most Wayland panels. A click
  on the icon opens the console ("activate"); the menu opens on the other button.
- pystray's X11 icon, when no StatusNotifierWatcher runs but an X11 system tray (XEmbed)
  does.

With a session bus the host first says ``{"event": "waiting"}``: the first ``set`` gives the
icon its picture, and the host says ``ready`` once a StatusNotifierWatcher took the icon.
With neither a watcher nor an X11 tray it says ``{"event": "unavailable", "reason"}`` and
keeps waiting: when a watcher appears (an extension turned on, a panel restarted) it
registers the icon and says ``ready``, and when the watcher goes away it says
``unavailable`` again. Without a session bus it exits.
"""

from __future__ import annotations

import html
import importlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

_write_lock = threading.Lock()

EXTRA = "install quotemem[tray]"
GNOME_REASON = "GNOME shows it only with the AppIndicator extension"
NO_TRAY_REASON = "this desktop has no system tray"
REFUSED_REASON = "the tray icon could not start"

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM = "org.kde.StatusNotifierItem"
ITEM_PATH = "/StatusNotifierItem"
MENU = "com.canonical.dbusmenu"
MENU_PATH = "/MenuBar"
BUS = "org.freedesktop.DBus"
PROPERTIES = "org.freedesktop.DBus.Properties"
INTROSPECTABLE = "org.freedesktop.DBus.Introspectable"
PEER = "org.freedesktop.DBus.Peer"
NOTIFICATIONS = "org.freedesktop.Notifications"
ICON_SIZES = (16, 22, 24, 32, 48, 64)
"""The IconPixmap sizes; the tray picks the one that fits its panel."""
POLL_SECONDS = 0.25
STOP_SECONDS = 2.0


def send(payload: dict[str, object]) -> None:
    line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    with _write_lock:
        try:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        except (OSError, ValueError):
            pass


def send_error(message: str) -> None:
    send({"event": "error", "message": message[:300]})


def send_unavailable(reason: str) -> None:
    send({"event": "unavailable", "reason": reason[:300]})


def launch(argv: object) -> None:
    if not isinstance(argv, list) or not argv:
        return
    try:
        subprocess.Popen(
            [str(part) for part in cast(list[object], argv)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
            start_new_session=True)
    except OSError as error:
        send_error(f"launch failed: {error.strerror or error}")


def no_tray_reason(environ: Mapping[str, str]) -> str:
    """Why no icon shows on a desktop without a tray: GNOME needs its extension."""
    desktops = environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    return GNOME_REASON if "GNOME" in desktops else NO_TRAY_REASON


def session_bus_address(environ: Mapping[str, str]) -> str | None:
    """``DBUS_SESSION_BUS_ADDRESS``, else ``$XDG_RUNTIME_DIR/bus`` when it exists."""
    address = environ.get("DBUS_SESSION_BUS_ADDRESS", "").strip()
    if address:
        return address
    runtime = environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime and os.path.exists(os.path.join(runtime, "bus")):
        return "unix:path=" + os.path.join(runtime, "bus")
    return None


def xembed_tray(environ: Mapping[str, str]) -> bool:
    """Whether an X11 system tray owns ``_NET_SYSTEM_TRAY_S<screen>`` on ``DISPLAY``."""
    if not environ.get("DISPLAY", "").strip():
        return False
    try:
        xdisplay: Any = importlib.import_module("Xlib.display")
        display: Any = xdisplay.Display()
    except Exception:  # noqa: BLE001 - no python-xlib, or no X server to talk to
        return False
    try:
        atom = display.intern_atom(f"_NET_SYSTEM_TRAY_S{display.get_default_screen()}")
        owner: Any = display.get_selection_owner(atom)
        return bool(getattr(owner, "id", owner))
    except Exception:  # noqa: BLE001
        return False
    finally:
        display.close()


def icon_pixmaps(image: Any, path: str) -> list[tuple[int, int, bytes]]:
    """A PNG as StatusNotifierItem pixmaps: ARGB32 in network byte order, at `ICON_SIZES`."""
    with image.open(path) as opened:
        rgba: Any = opened.convert("RGBA")
    pixmaps: list[tuple[int, int, bytes]] = []
    for size in ICON_SIZES:
        scaled: Any = rgba if rgba.size == (size, size) else rgba.resize(
            (size, size), image.Resampling.LANCZOS)
        red, green, blue, alpha = scaled.split()
        pixmaps.append((size, size, image.merge("RGBA", (alpha, red, green, blue)).tobytes()))
    return pixmaps


class View:
    """What both ways of showing the icon share: the reader of standard input."""

    quitting = False

    def apply_set(self, op: dict[str, Any]) -> None:
        raise NotImplementedError

    def notify(self, title: str, body: str) -> None:
        raise NotImplementedError

    def quit(self) -> None:
        raise NotImplementedError

    def handle(self, line: str) -> None:
        try:
            parsed: object = json.loads(line)
        except ValueError:
            send_error("unreadable line")
            return
        if not isinstance(parsed, dict):
            return
        op = cast(dict[str, Any], parsed)
        kind = op.get("op")
        try:
            if kind == "set":
                self.apply_set(op)
            elif kind == "notify":
                self.notify(str(op.get("title") or ""), str(op.get("text") or ""))
            elif kind == "launch":
                launch(op.get("argv"))
            elif kind == "quit":
                self.quit()
        except Exception as error:  # noqa: BLE001 - one bad op never ends the host
            send_error(f"{kind} failed: {type(error).__name__}")

    def read(self) -> None:
        for raw in sys.stdin.buffer:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self.handle(line)
            if self.quitting:
                return
        self.quit()


class XembedIcon(View):
    """pystray's X11 icon (an XEmbed tray) and the reader of standard input."""

    def __init__(self, pystray: Any, image: Any) -> None:
        self.pystray = pystray
        self.image = image
        self.icon: Any = pystray.Icon("quotemem", image.new("RGBA", (64, 64), (0, 0, 0, 0)),
                                      "QuoteMem")
        self.icon_path: str = ""

    def item(self, entry: dict[str, Any]) -> Any:
        if entry.get("sep"):
            return self.pystray.Menu.SEPARATOR
        ident = str(entry.get("id") or "")

        def chosen(_icon: Any, _item: Any) -> None:
            send({"event": "activate"} if ident == "open" else {"event": "menu", "id": ident})

        return self.pystray.MenuItem(str(entry.get("label") or ""), chosen,
                                     default=bool(entry.get("default")),
                                     enabled=entry.get("enabled") is not False)

    def apply_set(self, op: dict[str, Any]) -> None:
        path = op.get("icon")
        if isinstance(path, str) and path and path != self.icon_path:
            with self.image.open(path) as opened:
                self.icon.icon = opened.convert("RGBA")
            self.icon_path = path
        self.icon.title = str(op.get("tooltip") or "QuoteMem")
        entries = op.get("menu")
        if isinstance(entries, list):
            items = [self.item(cast(dict[str, Any], entry)) for entry in cast(list[object], entries)
                     if isinstance(entry, dict)]
            self.icon.menu = self.pystray.Menu(*items)
            self.icon.update_menu()
        if self.icon_path and not self.icon.visible:
            self.icon.visible = True

    def notify(self, title: str, body: str) -> None:
        if getattr(self.icon, "HAS_NOTIFICATION", False):
            self.icon.notify(body, title)

    def quit(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        send({"event": "closed"})
        # The icon stops through the X server. The host ends even if that never answers.
        ending = threading.Timer(STOP_SECONDS, os._exit, (0,))
        ending.daemon = True
        ending.start()
        self.icon.stop()

    def run(self) -> None:
        def setup(_icon: Any) -> None:
            threading.Thread(target=self.read, name="stdin", daemon=True).start()
            # An icon without notifications says so: the service then shows an approval code
            # only on its terminal.
            send({"event": "ready"} if getattr(self.icon, "HAS_NOTIFICATION", False)
                 else {"event": "ready", "notify": False})

        self.icon.run(setup=setup)


class Fault(Exception):
    """A D-Bus error reply: its error name and message."""

    def __init__(self, name: str, text: str) -> None:
        super().__init__(text)
        self.name = name
        self.text = text


type Arguments = tuple[tuple[str, ...], tuple[str, ...]]
"""A method's argument types: what it takes and what it returns."""

_ITEM_METHODS: dict[str, Arguments] = {
    "ContextMenu": (("i", "i"), ()), "Activate": (("i", "i"), ()),
    "SecondaryActivate": (("i", "i"), ()), "Scroll": (("i", "s"), ()),
}
_ITEM_SIGNALS: dict[str, tuple[str, ...]] = {
    "NewTitle": (), "NewIcon": (), "NewAttentionIcon": (), "NewOverlayIcon": (),
    "NewToolTip": (), "NewStatus": ("s",),
}
_MENU_METHODS: dict[str, Arguments] = {
    "GetLayout": (("i", "i", "as"), ("u", "(ia{sv}av)")),
    "GetGroupProperties": (("ai", "as"), ("a(ia{sv})",)),
    "GetProperty": (("i", "s"), ("v",)),
    "Event": (("i", "s", "v", "u"), ()),
    "EventGroup": (("a(isvu)",), ("ai",)),
    "AboutToShow": (("i",), ("b",)),
    "AboutToShowGroup": (("ai",), ("ai", "ai")),
}
_MENU_SIGNALS: dict[str, tuple[str, ...]] = {
    "ItemsPropertiesUpdated": ("a(ia{sv})", "a(ias)"), "LayoutUpdated": ("u", "i"),
    "ItemActivationRequested": ("i", "u"),
}
_MENU_PROPERTIES: dict[str, tuple[str, object]] = {
    "Version": ("u", 3), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"),
    "IconThemePath": ("as", []),
}
_STANDARD_METHODS: dict[str, dict[str, Arguments]] = {
    INTROSPECTABLE: {"Introspect": ((), ("s",))},
    PROPERTIES: {"Get": (("s", "s"), ("v",)), "GetAll": (("s",), ("a{sv}",)),
                 "Set": (("s", "s", "v"), ())},
    PEER: {"Ping": ((), ())},
}


def signatures(methods: Mapping[str, Arguments]) -> dict[str, str]:
    """Each method's input signature, as a call carries it."""
    return {name: "".join(takes) for name, (takes, _gives) in methods.items()}


def introspection(interface: str, properties: Mapping[str, tuple[str, object]],
                  methods: Mapping[str, Arguments], signals: Mapping[str, tuple[str, ...]]) -> str:
    """The introspection XML of one object: its interface and the standard ones."""
    def method(name: str, arguments: Arguments) -> str:
        takes, gives = arguments
        args = [f'<arg type="{kind}" direction="in"/>' for kind in takes]
        args += [f'<arg type="{kind}" direction="out"/>' for kind in gives]
        return f'  <method name="{name}">{"".join(args)}</method>'

    lines = ["<node>", f' <interface name="{interface}">']
    lines += [f'  <property name="{name}" type="{kind}" access="read"/>'
              for name, (kind, _value) in properties.items()]
    lines += [method(name, arguments) for name, arguments in methods.items()]
    lines += [f'  <signal name="{name}">'
              + "".join(f'<arg type="{kind}"/>' for kind in kinds) + "</signal>"
              for name, kinds in signals.items()]
    lines.append(" </interface>")
    for standard, members in _STANDARD_METHODS.items():
        lines.append(f' <interface name="{standard}">')
        lines += [method(name, arguments) for name, arguments in members.items()]
        lines.append(" </interface>")
    lines.append("</node>")
    return "\n".join(lines)


def menu_properties(entry: Mapping[str, Any], names: list[str]) -> dict[str, tuple[str, object]]:
    """One menu entry's dbusmenu properties (all of them when `names` is empty)."""
    if entry.get("sep"):
        found: dict[str, tuple[str, object]] = {"type": ("s", "separator")}
    else:
        # dbusmenu reads "_" as the mnemonic mark; "__" is a plain underscore.
        found = {"label": ("s", str(entry.get("label") or "").replace("_", "__")),
                 "enabled": ("b", entry.get("enabled") is not False), "visible": ("b", True)}
    return {name: value for name, value in found.items() if not names or name in names}


class StatusNotifier(View):
    """The icon as a StatusNotifierItem with a dbusmenu menu, over one session bus connection.

    The main thread reads the bus; a second thread reads standard input. Calls this host
    makes (registration, notifications) never wait: their replies come through the same loop.
    """

    def __init__(self, jeepney: Any, connection: Any, image: Any,
                 environ: Mapping[str, str]) -> None:
        self.j = jeepney
        self.bus = connection
        self.image = image
        self.environ = environ
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.stopped = threading.Event()
        self.replies: dict[int, Callable[[Any], None]] = {}
        self.service: str = connection.unique_name
        self.watcher = False
        self.status = "Active"
        self.tooltip = "QuoteMem"
        self.icon_path: str = ""
        self.pixmaps: list[tuple[int, int, bytes]] = []
        self.entries: list[dict[str, Any]] = []
        self.revision = 0
        self.shown = False
        """Whether the icon has its first picture (the first ``set``)."""
        self.registered = False
        self.held: tuple[str, str] | None = None
        """A notification that waits for the icon to show (the first-start notice)."""
        self.told: tuple[str, str | None] | None = None
        """What the service was told last: ``ready`` or ``unavailable`` and its reason."""

    # Set-up -------------------------------------------------------------------------
    def prepare(self) -> bool:
        """Take a StatusNotifierItem name, follow the watcher; whether a watcher runs."""
        bus: Any = self.j.message_bus
        wanted = f"{ITEM}-{os.getpid()}-1"
        reply: Any = self.bus.send_and_get_reply(bus.RequestName(wanted, 4), timeout=5)
        if self._returned(reply) and reply.body and reply.body[0] == 1:
            self.service = wanted
        rule: Any = self.j.MatchRule(type="signal", sender=BUS, interface=BUS,
                                     member="NameOwnerChanged", path="/org/freedesktop/DBus")
        rule.add_arg_condition(0, WATCHER)
        self.bus.send_and_get_reply(bus.AddMatch(rule), timeout=5)
        reply = self.bus.send_and_get_reply(bus.NameHasOwner(WATCHER), timeout=5)
        self.watcher = bool(self._returned(reply) and reply.body and reply.body[0])
        return self.watcher

    def _returned(self, message: Any) -> bool:
        return message.header.message_type == self.j.MessageType.method_return

    # Sending ------------------------------------------------------------------------
    def post(self, message: Any) -> None:
        with self.send_lock:
            self.bus.send(message)

    def call(self, message: Any, on_reply: Callable[[Any], None] | None) -> None:
        if on_reply is None:
            message.header.flags |= self.j.MessageFlag.no_reply_expected
        with self.send_lock:
            serial = next(self.bus.outgoing_serial)
            if on_reply is not None:
                with self.lock:
                    self.replies[serial] = on_reply
            self.bus.send(message, serial=serial)

    def signal(self, path: str, interface: str, name: str, signature: str | None = None,
               body: tuple[object, ...] = ()) -> None:
        self.post(self.j.new_signal(self.j.DBusAddress(path, interface=interface), name,
                                    signature, body))

    def tell(self, kind: str, reason: str | None = None) -> None:
        """Tell the service the icon shows (``ready``) or why it does not, once per change."""
        with self.lock:
            if self.told == (kind, reason):
                return
            self.told = (kind, reason)
        if kind == "ready":
            send({"event": "ready"})
        else:
            send_unavailable(reason or NO_TRAY_REASON)

    # The watcher --------------------------------------------------------------------
    def register(self) -> None:
        watcher = self.j.DBusAddress(WATCHER_PATH, bus_name=WATCHER, interface=WATCHER)
        self.call(self.j.new_method_call(watcher, "RegisterStatusNotifierItem", "s",
                                         (self.service,)), self.on_registered)

    def on_registered(self, reply: Any) -> None:
        if self._returned(reply):
            with self.lock:
                self.registered = True
                held, self.held = self.held, None
            self.tell("ready")
            if held is not None:
                self.notify(*held)
            return
        name = reply.header.fields.get(self.j.HeaderFields.error_name)
        send_error(f"the tray refused the icon: {name}")
        self.tell("unavailable", REFUSED_REASON)

    def attach(self) -> None:
        """Register with the watcher, or tell the service why the icon cannot show."""
        with self.lock:
            watcher = self.watcher
        if watcher:
            self.register()
        else:
            self.tell("unavailable", no_tray_reason(self.environ))

    def owner_changed(self, body: tuple[Any, ...]) -> None:
        if len(body) != 3 or body[0] != WATCHER:
            return
        with self.lock:
            self.watcher = bool(body[2])
            self.registered = False
            shown = self.shown
        if shown:
            self.attach()

    # The service's ops ----------------------------------------------------------------
    def apply_set(self, op: dict[str, Any]) -> None:
        changed: list[str] = []
        path = op.get("icon")
        with self.lock:
            if isinstance(path, str) and path and path != self.icon_path:
                self.pixmaps = icon_pixmaps(self.image, path)
                self.icon_path = path
                changed.append("icon")
            status = "NeedsAttention" if op.get("state") == "attention" else "Active"
            if status != self.status:
                self.status = status
                changed.append("status")
            tooltip = str(op.get("tooltip") or "QuoteMem")
            if tooltip != self.tooltip:
                self.tooltip = tooltip
                changed.append("tooltip")
            entries = op.get("menu")
            if isinstance(entries, list):
                fresh = [cast(dict[str, Any], entry) for entry in cast(list[object], entries)
                         if isinstance(entry, dict)]
                if fresh != self.entries:
                    self.entries = fresh
                    self.revision += 1
                    changed.append("menu")
            first = not self.shown and bool(self.pixmaps)
            self.shown = self.shown or first
            revision = self.revision
            status = self.status
        if "icon" in changed:
            self.signal(ITEM_PATH, ITEM, "NewIcon")
            self.signal(ITEM_PATH, ITEM, "NewAttentionIcon")
        if "status" in changed:
            self.signal(ITEM_PATH, ITEM, "NewStatus", "s", (status,))
        if "tooltip" in changed:
            self.signal(ITEM_PATH, ITEM, "NewToolTip")
        if "menu" in changed:
            self.signal(MENU_PATH, MENU, "LayoutUpdated", "ui", (revision, 0))
        if first:
            self.attach()

    def notify(self, title: str, body: str) -> None:
        with self.lock:
            if not self.registered:
                self.held = (title, body)
                return
            icon = Path(self.icon_path).as_uri() if os.path.isabs(self.icon_path) else ""
        target = self.j.DBusAddress("/org/freedesktop/Notifications", bus_name=NOTIFICATIONS,
                                    interface=NOTIFICATIONS)
        self.call(self.j.new_method_call(
            target, "Notify", "susssasa{sv}i",
            ("QuoteMem", 0, icon, title, html.escape(body, quote=False), [], {}, -1)), None)

    def quit(self) -> None:
        with self.lock:
            if self.quitting:
                return
            self.quitting = True
        send({"event": "closed"})
        self.stopped.set()

    # Incoming messages ----------------------------------------------------------------
    def dispatch(self, message: Any) -> None:
        j = self.j
        header: Any = message.header
        kind = header.message_type
        fields: Any = header.fields
        if kind in (j.MessageType.method_return, j.MessageType.error):
            with self.lock:
                on_reply = self.replies.pop(fields.get(j.HeaderFields.reply_serial, -1), None)
            if on_reply is not None:
                on_reply(message)
            return
        if kind == j.MessageType.signal:
            if (fields.get(j.HeaderFields.sender) == BUS
                    and fields.get(j.HeaderFields.member) == "NameOwnerChanged"):
                self.owner_changed(tuple(message.body))
            return
        if kind != j.MessageType.method_call:
            return
        try:
            reply = self.answer(message)
        except Fault as fault:
            reply = j.new_error(message, fault.name, "s", (fault.text[:200],))
        except Exception as error:  # noqa: BLE001 - one bad call never ends the host
            reply = j.new_error(message, "org.freedesktop.DBus.Error.Failed", "s",
                                (type(error).__name__,))
        if not header.flags & j.MessageFlag.no_reply_expected:
            self.post(reply)

    def answer(self, message: Any) -> Any:
        j = self.j
        fields: Any = message.header.fields
        path = fields.get(j.HeaderFields.path)
        interface = fields.get(j.HeaderFields.interface)
        member = str(fields.get(j.HeaderFields.member))
        signature = str(fields.get(j.HeaderFields.signature) or "")
        body: tuple[Any, ...] = tuple(message.body)
        if path not in (ITEM_PATH, MENU_PATH):
            raise Fault("org.freedesktop.DBus.Error.UnknownObject", f"no object at {path}")
        if interface == PEER and member == "Ping":
            return j.new_method_return(message)
        if interface == INTROSPECTABLE and member == "Introspect":
            xml = (introspection(ITEM, self.item_properties(), _ITEM_METHODS, _ITEM_SIGNALS)
                   if path == ITEM_PATH
                   else introspection(MENU, _MENU_PROPERTIES, _MENU_METHODS, _MENU_SIGNALS))
            return j.new_method_return(message, "s", (xml,))
        if interface == PROPERTIES:
            self._expect(signatures(_STANDARD_METHODS[PROPERTIES]), member, signature)
            if path == ITEM_PATH:
                return self.properties(message, member, body, ITEM, self.item_properties())
            return self.properties(message, member, body, MENU, _MENU_PROPERTIES)
        if path == ITEM_PATH and interface in (ITEM, None) and member in _ITEM_METHODS:
            self._expect(signatures(_ITEM_METHODS), member, signature)
            if member == "Activate":
                send({"event": "activate"})
            return j.new_method_return(message)
        if path == MENU_PATH and interface in (MENU, None) and member in _MENU_METHODS:
            self._expect(signatures(_MENU_METHODS), member, signature)
            return self.menu_call(message, member, body)
        raise Fault("org.freedesktop.DBus.Error.UnknownMethod", f"no method {member}")

    @staticmethod
    def _expect(table: Mapping[str, str], member: str, signature: str) -> None:
        if member not in table:
            raise Fault("org.freedesktop.DBus.Error.UnknownMethod", f"no method {member}")
        if table[member] != signature:
            raise Fault("org.freedesktop.DBus.Error.InvalidArgs",
                        f"{member} takes ({table[member]})")

    def properties(self, message: Any, member: str, body: tuple[Any, ...], interface: str,
                   values: Mapping[str, tuple[str, object]]) -> Any:
        j = self.j
        if member == "Set":
            raise Fault("org.freedesktop.DBus.Error.PropertyReadOnly", "read-only")
        if body[0] not in (interface, ""):
            raise Fault("org.freedesktop.DBus.Error.UnknownInterface", "no such interface")
        if member == "GetAll":
            return j.new_method_return(message, "a{sv}", (dict(values),))
        if body[1] not in values:
            raise Fault("org.freedesktop.DBus.Error.UnknownProperty", "no such property")
        return j.new_method_return(message, "v", (values[body[1]],))

    def item_properties(self) -> dict[str, tuple[str, object]]:
        with self.lock:
            pixmaps = list(self.pixmaps)
            status = self.status
            tooltip = self.tooltip
        return {
            "Category": ("s", "ApplicationStatus"), "Id": ("s", "quotemem"),
            "Title": ("s", "QuoteMem"), "Status": ("s", status), "WindowId": ("i", 0),
            "IconName": ("s", ""), "IconPixmap": ("a(iiay)", pixmaps),
            "OverlayIconName": ("s", ""), "OverlayIconPixmap": ("a(iiay)", []),
            "AttentionIconName": ("s", ""), "AttentionIconPixmap": ("a(iiay)", pixmaps),
            "AttentionMovieName": ("s", ""),
            "ToolTip": ("(sa(iiay)ss)", ("", [], tooltip, "")),
            "ItemIsMenu": ("b", False), "Menu": ("o", MENU_PATH), "IconThemePath": ("s", ""),
        }

    # The menu -----------------------------------------------------------------------
    def menu_call(self, message: Any, member: str, body: tuple[Any, ...]) -> Any:
        j = self.j
        with self.lock:
            entries = list(self.entries)
            revision = self.revision
        if member == "GetLayout":
            parent, depth, names = cast(int, body[0]), cast(int, body[1]), list(body[2])
            layout: tuple[int, dict[str, tuple[str, object]], list[tuple[str, object]]]
            if parent == 0:
                children: list[tuple[str, object]] = [] if depth == 0 else [
                    ("(ia{sv}av)", (number, menu_properties(entry, names), []))
                    for number, entry in enumerate(entries, start=1)]
                root: dict[str, tuple[str, object]] = {"children-display": ("s", "submenu")}
                layout = (0, {k: v for k, v in root.items() if not names or k in names},
                          children)
            elif 1 <= parent <= len(entries):
                layout = (parent, menu_properties(entries[parent - 1], names), [])
            else:
                raise Fault("org.freedesktop.DBus.Error.InvalidArgs", "no such item")
            return j.new_method_return(message, "u(ia{sv}av)", (revision, layout))
        if member == "GetGroupProperties":
            wanted: list[int] = list(body[0]) or list(range(1, len(entries) + 1))
            found = [(number, menu_properties(entries[number - 1], list(body[1])))
                     for number in wanted if 1 <= number <= len(entries)]
            return j.new_method_return(message, "a(ia{sv})", (found,))
        if member == "GetProperty":
            number, name = cast(int, body[0]), cast(str, body[1])
            values = menu_properties(entries[number - 1], []) if 1 <= number <= len(entries) \
                else {}
            if name not in values:
                raise Fault("org.freedesktop.DBus.Error.InvalidArgs", "no such property")
            return j.new_method_return(message, "v", (values[name],))
        if member == "Event":
            if body[1] == "clicked":
                self.choose(entries, cast(int, body[0]))
            return j.new_method_return(message)
        if member == "EventGroup":
            errors = [event[0] for event in body[0] if not 1 <= event[0] <= len(entries)]
            for event in body[0]:
                if event[1] == "clicked":
                    self.choose(entries, event[0])
            return j.new_method_return(message, "ai", (errors,))
        if member == "AboutToShow":
            return j.new_method_return(message, "b", (False,))
        return j.new_method_return(message, "aiai", ([], []))

    @staticmethod
    def choose(entries: list[dict[str, Any]], number: int) -> None:
        """Report a clicked menu entry, as the other hosts do; disabled entries do nothing."""
        if not 1 <= number <= len(entries):
            return
        entry = entries[number - 1]
        if entry.get("sep") or entry.get("enabled") is False:
            return
        ident = str(entry.get("id") or "")
        send({"event": "activate"} if ident == "open" else {"event": "menu", "id": ident})

    # The loop -----------------------------------------------------------------------
    def run(self) -> int:
        threading.Thread(target=self.read, name="stdin", daemon=True).start()
        send({"event": "waiting"})
        try:
            while not self.stopped.is_set():
                try:
                    message = self.bus.receive(timeout=POLL_SECONDS)
                except TimeoutError:
                    continue
                self.dispatch(message)
        except Exception as error:  # noqa: BLE001 - the session bus went away
            if self.stopped.is_set():
                return 0
            send_error(f"session bus failed: {type(error).__name__}")
            return 1
        finally:
            self.bus.close()
        return 0


def connect(environ: Mapping[str, str]) -> tuple[Any, Any, str | None]:
    """jeepney and a session bus connection, else None and why not (None: no bus)."""
    try:
        jeepney: Any = importlib.import_module("jeepney")
        blocking: Any = importlib.import_module("jeepney.io.blocking")
    except ImportError:
        return None, None, EXTRA
    address = session_bus_address(environ)
    if address is None:
        return jeepney, None, None
    try:
        return jeepney, blocking.open_dbus_connection(bus=address), None
    except Exception:  # noqa: BLE001 - an address that does not answer is no bus
        return jeepney, None, None


def show_xembed(image: Any) -> int:
    """Show the icon with pystray's X11 backend (an XEmbed tray runs)."""
    os.environ["PYSTRAY_BACKEND"] = "xorg"
    try:
        pystray: Any = importlib.import_module("pystray")
    except ImportError:
        send_unavailable(EXTRA)
        return 3
    try:
        XembedIcon(pystray, image).run()
    except Exception as error:  # noqa: BLE001
        send_error(f"host failed: {type(error).__name__}")
        return 1
    return 0


def main() -> int:
    environ = os.environ
    try:
        image: Any = importlib.import_module("PIL.Image")
    except ImportError:
        send_unavailable(EXTRA)
        return 3
    jeepney, connection, missing = connect(environ)
    if connection is not None:
        notifier = StatusNotifier(jeepney, connection, image, environ)
        try:
            watcher = notifier.prepare()
        except Exception as error:  # noqa: BLE001
            send_error(f"session bus failed: {type(error).__name__}")
            connection.close()
        else:
            if watcher or not xembed_tray(environ):
                return notifier.run()
            connection.close()
            return show_xembed(image)
    if xembed_tray(environ):
        return show_xembed(image)
    send_unavailable(missing or no_tray_reason(environ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
