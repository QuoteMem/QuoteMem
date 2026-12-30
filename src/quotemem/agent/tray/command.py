"""``quotemem open``: open the memory console of the running service in a window.

It finds the service and its token as ``quotemem memories`` does
(`quotemem.agent.client`), checks that the program on the port holds the token before the
token is sent, and asks the service for a one-time console link (``POST
/agent/console/code`` with ``{"show_tray": true}``, which also shows the tray icon again if
it was hidden). The link opens in a window of its own (`open_app_window`); with
``--no-window``, or where no window can open (Linux without a display), it is printed
instead. The console answers only on this computer, so the service must be on it. This
command never starts a service: when none answers it says so and how to start one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, cast
from urllib.parse import urlsplit

import httpx

from quotemem.agent.tray.browser import can_show_window, launch_detached, open_app_window
from quotemem.core.errors import QuoteMemError

CONSOLE_CODE_ROUTE: Final = "/agent/console/code"
CONSOLE_LINK: Final = re.compile(
    r"http://(?:127\.0\.0\.1|localhost|\[::1\]):(\d{1,5})/console/#code=[0-9a-f]{64}")
"""The only kind of link the console route answers with, and the only one opened."""


def console_link(
    url: str, token: str, *, folder: Path | None = None, timeout_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Ask the service of ``folder`` at ``url`` for a one-time console link.

    Raises:
        QuoteMemError: ``service_unreachable`` when nothing answers (`unreachable`); the check's
            refusals (`verify_listener`); ``schema_mismatch`` for a service without the console
            (an older release); ``service_unhealthy`` while it starts and for an answer
            that is not a console link of this service; else the service's code.
    """
    from quotemem.agent.client import ListenerClient, unreachable, verify_listener

    try:
        with ListenerClient(timeout_seconds=timeout_seconds, transport=transport) as client:
            target = verify_listener(url, token, folder=folder,
                                     timeout_seconds=timeout_seconds, client=client)
            response = client.post(target + CONSOLE_CODE_ROUTE, json={"show_tray": True},
                                   headers={"Authorization": f"Bearer {token}"})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise unreachable(url, folder) from None
    except httpx.HTTPError:
        raise QuoteMemError("service_unhealthy", "The service did not finish answering") from None
    try:
        document: object = response.json()
    except ValueError:
        document = None
    fields = cast(dict[str, object], document) if isinstance(document, dict) else {}
    if response.status_code == 404:
        raise QuoteMemError("schema_mismatch", "This service has no memory console: it is "
                            "from an older release. Stop it (`npx quotemem stop`) and start "
                            "the current release")
    if response.status_code == 503:
        raise QuoteMemError("service_unhealthy", "The service is still starting; run "
                            "`quotemem open` again in a few seconds")
    if response.status_code != 200:
        code = fields.get("code")
        raise QuoteMemError(code if isinstance(code, str) else "service_unhealthy",
                            f"The service answered {response.status_code}")
    link = fields.get("url")
    matched = CONSOLE_LINK.fullmatch(link) if isinstance(link, str) else None
    if matched is None or int(matched.group(1)) != (urlsplit(target).port or 80):
        raise QuoteMemError("service_unhealthy", "The service did not answer with a console "
                            "link of its own; nothing was opened")
    return cast(str, link)


def open_console(
    data_dir: Path, *, url: str, environment: Mapping[str, str], window: bool = True,
    timeout_seconds: float = 10.0, transport: httpx.BaseTransport | None = None,
    launch: Callable[[Sequence[str]], None] | None = None,
    say: Callable[[dict[str, object]], None] | None = None, platform: str | None = None,
) -> int:
    """``quotemem open``: open (or with ``window=False`` print) a console link; 0 on success.

    Raises:
        QuoteMemError: `console_link`'s refusals; ``schema_invalid`` for a service on
            another computer; the token's refusals (`service_token`).
        OSError: When the window cannot be started.
    """
    from quotemem.agent.client import is_local, service_token

    if not is_local(url):
        raise QuoteMemError("schema_invalid", "The memory console opens only for a service on "
                            "this computer (localhost, 127.0.0.1 or [::1])")
    token = service_token(url, data_dir, environment)
    link = console_link(url, token, folder=data_dir, timeout_seconds=timeout_seconds,
                        transport=transport)
    show_console_link(link, environment=environment, window=window, launch=launch, say=say,
                      platform=platform)
    return 0


def show_console_link(
    link: str, *, environment: Mapping[str, str], window: bool,
    launch: Callable[[Sequence[str]], None] | None = None,
    say: Callable[[dict[str, object]], None] | None = None, platform: str | None = None,
) -> None:
    """Present a one-time console link for the normal or demo service."""
    from quotemem.core.terminal import notice

    report = say or notice
    console = link.split("#", 1)[0]
    if not window:
        print(link, flush=True)
        return
    argv = open_app_window(link, environment, platform=platform) \
        if can_show_window(environment, platform=platform) else None
    if argv is None:
        print(link, flush=True)
        report({"status": "no_opener", "console": console,
                "message": "Open the printed link in a browser within a minute"})
        return
    (launch or launch_detached)(argv)
    report({"status": "opened", "console": console})
