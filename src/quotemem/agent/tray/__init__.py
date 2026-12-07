"""The tray icon of a running service and the window of its memory console.

- `TrayController` (``controller``): starts one small host program that shows the icon in
  the taskbar or menu bar and tells it what to show; it decides the state, the words and
  what each menu item does.
- `open_app_window` (``browser``): the program that opens a console link in a window of
  its own (Edge, Chrome, Chromium or Brave), else in the default browser.
- `open_console` (``command``): ``quotemem open``.
"""

from quotemem.agent.tray.browser import file_browser_argv, launch_detached, open_app_window
from quotemem.agent.tray.controller import TrayController, tray_state
from quotemem.agent.tray.session import gui_session, tray_mode, tray_wanted
from quotemem.agent.tray.strings import ui_language

__all__ = [
    "TrayController",
    "file_browser_argv",
    "gui_session",
    "launch_detached",
    "open_app_window",
    "tray_mode",
    "tray_state",
    "tray_wanted",
    "ui_language",
]
