"""The host and Haidass paths with an HTTP stub and a subprocess stub."""

from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from quotemem.agent.probe import probe_embedding
from quotemem.agent.routing import ProviderRoutes, RoutedAsyncClient, RoutedClient
from quotemem.agent.serve import AgentServeOptions, check
from quotemem.agent.settings import CANONICAL_EMBEDDING_BASE_URL, resolve_endpoints
from quotemem.core.errors import QuoteMemError
from quotemem.providers.config import EMBEDDING_MODEL

HOST = {
    "QUOTEMEM_HOST_CHAT_BASE_URL": "http://127.0.0.1:9123/v1",
    "QUOTEMEM_HOST_CHAT_MODEL": "host-alias",
    "QUOTEMEM_HOST_CHAT_TOKEN": "scoped-token",
}
LOCAL = {
    "QUOTEMEM_EMBED_BACKEND": "haidass",
    "QUOTEMEM_HAIDASS_EXECUTABLE": "native-embedding-engine",
    "QUOTEMEM_HAIDASS_MODEL_DIR": "local model",
    "QUOTEMEM_HAIDASS_PRECISION": "int8",
    "QUOTEMEM_HAIDASS_INT8_FILE": "weights.himg",
}


def _engine_result(payload: dict[str, Any], *, dimensions: int | None = None):
    width = payload["dimensions"] if dimensions is None else dimensions
    return subprocess.CompletedProcess([], 0, json.dumps({
        "model": payload["model"],
        "data": [{"index": i, "embedding": [1.0, *([0.0] * (width - 1))]}
                 for i, _ in enumerate(payload["input"])],
        "usage": {"prompt_tokens": 3, "total_tokens": 3},
    }).encode())


class AgentInferenceTest(unittest.TestCase):
    def test_check_uses_host_chat_and_native_embedding_without_provider_keys(self):
        def chat(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), HOST["QUOTEMEM_HOST_CHAT_BASE_URL"]
                             + "/chat/completions")
            self.assertEqual(request.headers["authorization"], "Bearer scoped-token")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "host-alias")
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            self.assertNotIn("thinking", payload)
            return httpx.Response(200, json={
                "model": "host-alias", "choices": [{"message": {"content": '{"ok": true}'}}],
            })

        def embed(command: list[str], **kwargs: Any):
            self.assertEqual(command, [
                "native-embedding-engine", "embed", "--model-dir", "local model",
                "--precision", "int8", "--int8-file", "weights.himg",
            ])
            self.assertNotIn("QUOTEMEM_HOST_CHAT_TOKEN", kwargs["env"])
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            payload = json.loads(kwargs["input"])
            self.assertEqual(payload["model"], "qwen3-embedding-4b-int8")
            self.assertEqual(payload["dimensions"], 2048)
            return _engine_result(payload)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("quotemem.agent.haidass.subprocess.run", side_effect=embed),
            patch.dict("os.environ", {"QUOTEMEM_HOST_CHAT_TOKEN": "scoped-token",
                                      "OPENAI_API_KEY": "not-for-the-child"}),
        ):
            data_dir = Path(directory) / "new-store"
            report = check(AgentServeOptions(data_dir=data_dir, dimensions=2048),
                           {**HOST, **LOCAL}, transport=httpx.MockTransport(chat))
            self.assertTrue(report["ok"], report)
            self.assertFalse(data_dir.exists())
            self.assertNotIn("scoped-token", json.dumps(report))

    def test_host_precedence_and_credentials(self):
        environment = {
            **HOST, **LOCAL, "OPENAI_BASE_URL": "https://upstream.example/v1",
            "OPENAI_MODEL": "ambient", "OPENAI_API_KEY": "ambient-key",
        }
        del environment["QUOTEMEM_HOST_CHAT_TOKEN"]
        chat, _ = resolve_endpoints(environment)
        self.assertTrue(chat.hosted)
        self.assertEqual(chat.base_url, HOST["QUOTEMEM_HOST_CHAT_BASE_URL"])
        self.assertEqual(chat.api_key, "")
        with self.assertRaisesRegex(QuoteMemError, "must use loopback"):
            resolve_endpoints({**environment, "QUOTEMEM_HOST_CHAT_BASE_URL":
                               "https://upstream.example/v1"})
        with self.assertRaisesRegex(QuoteMemError, "QUOTEMEM_EMBED_API_KEY"):
            resolve_endpoints({
                **HOST, "QUOTEMEM_EMBED_MODEL": "embedding",
                "QUOTEMEM_EMBED_BASE_URL": "https://upstream.example/v1",
            })

    def test_missing_engine_and_incorrect_dimensions_are_probe_failures(self):
        routes = ProviderRoutes(*resolve_endpoints({**HOST, **LOCAL}), 1024)
        with RoutedClient(routes) as client:
            with patch("quotemem.agent.haidass.subprocess.run", side_effect=FileNotFoundError):
                missing = probe_embedding(client, routes)
            self.assertFalse(missing.ok)
            self.assertEqual(missing.code, "ConnectError")
            with patch("quotemem.agent.haidass.subprocess.run", side_effect=(
                lambda *_, **kwargs: _engine_result(json.loads(kwargs["input"]), dimensions=32)
            )):
                wrong_size = probe_embedding(client, routes)
            self.assertFalse(wrong_size.ok)
            self.assertEqual(wrong_size.code, "dimension_mismatch")

    def test_async_native_route_and_timeout(self):
        async def run() -> None:
            async def embed(_: list[str], **kwargs: Any):
                return _engine_result(json.loads(kwargs["input"]))

            async def wait(*_: Any, **kwargs: Any):
                await asyncio.sleep(10)

            routes = ProviderRoutes(*resolve_endpoints({**HOST, **LOCAL}), 1024)
            body = {"model": EMBEDDING_MODEL, "input": ["first", "second"], "dimensions": 1024}
            async with RoutedAsyncClient(routes) as client:
                url = CANONICAL_EMBEDDING_BASE_URL + "/embeddings"
                with patch("quotemem.agent.haidass.anyio.run_process", side_effect=embed):
                    reply = (await client.post(url, json=body)).json()
                self.assertEqual(reply["model"], EMBEDDING_MODEL)
                self.assertEqual([row["index"] for row in reply["data"]], [0, 1])
                with patch("quotemem.agent.haidass.anyio.run_process", side_effect=wait):
                    with self.assertRaises(httpx.ReadTimeout):
                        await client.post(url, json=body, timeout=0.01)

        asyncio.run(run())
