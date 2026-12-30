"""A separate, loopback-only service for the editable example."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import httpx
from starlette.types import Receive, Scope, Send

from quotemem.agent.console.app import API_ROOT, ConsoleApp
from quotemem.agent.demo_control import (
    DemoControl,
    claim_owned,
    default_folder,
    erase,
    erase_owned,
    lifecycle,
)
from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.model_cache import LocalFiles, model_download
from quotemem.agent.places import stop_installs
from quotemem.agent.routing import RoutedClient
from quotemem.agent.serve import (
    AgentServeOptions,
    AgentService,
    agent_runtime,
    compose,
    drain_listener,
)
from quotemem.agent.sources import Source
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import scope_id
from quotemem.core.settings import Settings
from quotemem.service.listener import UvicornListener
from quotemem.store.finished import SAMPLE_USER, bound_id, load_sample
from quotemem.store.sample_vectors import DIMENSIONS, MODEL, WEIGHTS, sample_vectors


class DemoEmbedding(LocalModel):
    """Answer known inputs immediately. A search never starts a download."""

    def __init__(self, folder: Path) -> None:
        self.cancel = threading.Event()
        files = LocalFiles(cache=folder / "models", cancel=self.cancel.is_set)
        if files.model != MODEL or model_download(files.source).sha256 != WEIGHTS:
            raise QuoteMemError("binding_mismatch", "Rebuild the sample with this model")
        super().__init__(120, files)
        self.known = sample_vectors()
        self.ready = False

    def send(self, request: httpx.Request, remaining: float | None) -> httpx.Response:
        sent = json.loads(request.content)
        texts = sent["input"]
        if sent["model"] != MODEL:
            raise httpx.RemoteProtocolError("Wrong local embedding model")
        if all(text in self.known for text in texts):
            return httpx.Response(200, request=request, json={
                "model": MODEL,
                "data": [{"index": i, "embedding": self.known[text]}
                         for i, text in enumerate(texts)],
                "usage": {"prompt_tokens": len(texts), "total_tokens": len(texts)},
            })
        if not self.ready:
            raise httpx.ConnectError("Local search is starting", request=request)
        return super().send(request, remaining)

    def prepare(self) -> tuple[int, str]:
        result = super().prepare()
        self.ready = True
        return result

    def close(self) -> None:
        self.cancel.set()
        super().close()


def create_demo(folder: Path, port: int = 0, *, settings: Settings | None = None,
                owned: bool = False, options: AgentServeOptions | None = None) -> AgentService:
    """Open only a new or previously identified demo, with no inherited provider settings."""
    if not owned:
        with ExitStack() as owner:
            owner.enter_context(lifecycle(folder))
            service = create_demo(folder, port, settings=settings, owned=True, options=options)
            return replace(service, demo_owner=owner.pop_all())
    folder = claim_owned(folder, restoring=settings is not None)
    options = replace(options or AgentServeOptions(data_dir=folder), data_dir=folder, port=port,
                      default_user_id=SAMPLE_USER, dimensions=DIMENSIONS, multi_user=False,
                      user_configured=True)
    service = compose(options, {"QUOTEMEM_EMBED_PROVIDER": "local",
                                "QUOTEMEM_CHAT_REASONING": "off", "QUOTEMEM_TRAY": "off"},
                      settings=settings, demo=DemoEmbedding(folder))
    sources = service.gateway.sources
    assert sources is not None
    scope = scope_id("user", SAMPLE_USER)
    for memory in load_sample().memories:
        identity = bound_id(scope, 0, memory.item.object_id)
        sources.published[SAMPLE_USER, identity] = Source(
            "quotemem-demo", None, memory.item.created_at, "added")
    return service


class _Visit:
    """Drain the store's requests before answering Clear on the same console socket."""

    def __init__(self, console: ConsoleApp, port: int) -> None:
        self.console = console
        self.socket = UvicornListener(self, host="127.0.0.1", port=port)
        self.accepting = True
        self.readers = 0
        self.empty = asyncio.Event()
        self.empty.set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.accepting:
            await send({"type": "http.response.start", "status": 503, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        if scope["path"] == API_ROOT + "demo":
            await self.console(scope, receive, send)
            return
        self.readers += 1
        self.empty.clear()
        try:
            await self.console(scope, receive, send)
        finally:
            self.readers -= 1
            if not self.readers:
                self.empty.set()

    def withdraw(self) -> None:
        self.accepting = False

    def require_ready(self) -> None:
        self.socket.require_ready()

    async def drain(self, deadline: float) -> bool:
        self.withdraw()
        try:
            await asyncio.wait_for(self.empty.wait(), max(0, deadline - time.monotonic()))
            return True
        except TimeoutError:
            return False


async def _serve(folder: Path, port: int, setup: bool, show: Callable[[str], None],
                 environment: Mapping[str, str]) -> None:
    service = create_demo(folder, port, owned=True)
    console = service.gateway.console
    assert console is not None and isinstance(console.demo, DemoControl)
    control = console.demo
    control.offer(environment)
    visit = _Visit(console, port)
    with RoutedClient(service.routes) as client:
        runtime = agent_runtime(service, client)
        try:
            service.gateway.serving(runtime.start())
            runtime.attach_listener(visit)
            await visit.socket.start(time.monotonic() + 30)
            runtime.activate()
            service.store.attach(runtime.lifetime)
            service.store.load_sample(load_sample())
            control.serve(visit.socket.port, setup, show)
            await control.wait()
        finally:
            try:
                drained = await runtime.drain(time.monotonic() + 30)
                await asyncio.to_thread(console.builds.close)
                service.close_files()
                closed = await runtime.close_async(time.monotonic() + 30)
                await asyncio.to_thread(control.close)
                if not control.clearing:
                    await asyncio.to_thread(stop_installs, folder)
                elif drained.complete and closed:
                    await asyncio.to_thread(erase_owned, folder, control.confirmed)
                    control.removed = True
            finally:
                control.finished.set()
                await drain_listener(visit.socket)


def run_sample(*, port: int, setup: bool, show: Callable[[str], None],
               environment: Mapping[str, str], data_dir: Path | None = None,
               clear: bool = False, yes: bool = False, expected: str | None = None) -> int:
    """The command and setup share the same demo lifecycle."""
    if not 0 <= port <= 65535:
        raise QuoteMemError("schema_invalid", "Use a port between 0 and 65535")
    folder = (data_dir or default_folder()).expanduser().absolute()
    if clear:
        if not yes:
            raise QuoteMemError("schema_invalid", "Confirm before clearing the demo")
        erase(folder, expected, environment=environment)
        return 0
    try:
        with lifecycle(folder, environment):
            asyncio.run(_serve(folder, port, setup, show, environment))
    except KeyboardInterrupt:
        pass
    return 0
