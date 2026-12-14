"""Exercise the installer without a network, a model or the user's cache."""

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from quotemem.agent import local_embeddings as local
from quotemem.agent.provider_settings import ProviderSettings
from quotemem.agent.routing import ProviderRoutes
from quotemem.agent.settings import resolve_endpoints
from quotemem.core.errors import QuoteMemError
from quotemem.core.model_identity import LOCAL_MODELS, resolve_role


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class LocalTests(unittest.TestCase):
    def test_explicit_only(self):
        env = {"QUOTEMEM_CHAT_API_KEY": "fixture"}
        self.assertFalse(resolve_endpoints(env)[1].local)
        with self.assertRaises(QuoteMemError):
            resolve_role({**env, "QUOTEMEM_CHAT_PROVIDER": "local"}, "chat")
        env.update(QUOTEMEM_EMBED_PROVIDER="local", QUOTEMEM_EMBED_BASE_URL="https://example.org")
        role = resolve_role(env, "embed")
        self.assertIsNone(role.api_key)
        self.assertEqual(role.base_url, "")
        self.assertEqual(role.model, LOCAL_MODELS[0])
        self.assertNotIn("fixture", str(role.describe()))
        self.assertTrue(resolve_endpoints(env)[1].local)
        env.update(QUOTEMEM_EMBED_MODEL="Youtu-Embedding-2B")
        self.assertEqual(resolve_endpoints(env)[1].store_dimensions(None), 2048)
        with self.assertRaises(QuoteMemError):
            resolve_endpoints(env)[1].activate(1024)
        with self.assertRaises(QuoteMemError):
            resolve_endpoints({**env, "QUOTEMEM_EMBED_MODEL": "../anything"})

    def test_console_switch_and_failed_probe(self):
        env = {
            "QUOTEMEM_CHAT_API_KEY": "chat",
            "QUOTEMEM_EMBED_MODEL": LOCAL_MODELS[0],
            "QUOTEMEM_EMBED_BASE_URL": "https://example.org/v1",
            "QUOTEMEM_EMBED_API_KEY": "old-embedding-secret",
        }
        routes = ProviderRoutes(*resolve_endpoints(env), 1024)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(local, "start", return_value=Mock(
                url="http://127.0.0.1:3333/v1", token="local-only-token"
            )) as start,
            patch.object(local, "stop") as stop,
            patch("quotemem.agent.provider_settings.probe_providers") as probe,
        ):
            file = Path(tmp) / "service.env"
            file.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
            file.chmod(0o600)
            settings = ProviderSettings(env, routes, embedding_model=LOCAL_MODELS[0], env_file=file)
            with self.assertRaises(QuoteMemError):
                settings.change({"embed": {"provider": "local", "model": LOCAL_MODELS[1]}})
            start.assert_not_called()
            probe.return_value = Mock(ok=False)
            with self.assertRaises(QuoteMemError):
                settings.change({"embed": {"provider": "local"}})
            stop.assert_called_once()
            self.assertFalse(routes.embedding.local)
            self.assertIn("old-embedding-secret", file.read_text())
            probe.return_value = Mock(ok=True)
            settings.change({"embed": {"provider": "local"}})
            self.assertTrue(routes.embedding.local)
            self.assertNotIn("old-embedding-secret", file.read_text())
            self.assertNotIn("local-only-token", file.read_text() + str(settings.view()))
            settings.change({"embed": {"provider": "custom", "base_url": "https://example.org/v1",
                                       "api_key": "new"}})
            self.assertFalse(routes.embedding.local)
            self.assertEqual(stop.call_count, 2)

    def test_manifest(self):
        assets = local.catalog()
        self.assertEqual(set(assets.models), set(LOCAL_MODELS))
        self.assertEqual(set(assets.engines), {"macos-arm64", "windows-x86_64", "linux-x86_64"})
        for bundle in assets.models.values():
            self.assertEqual(
                set(bundle.files), {"tokenizer.json", "model.himg", "LICENSE", "NOTICE"}
            )
            self.assertTrue(bundle.parts)

    def test_multipart_offline_reuse_and_repair(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr("model.himg", b"weights")
            z.writestr("../ignored", b"outside")
        full = data.getvalue()
        payloads = {"engine": b"engine", "first": full[:7], "second": full[7:]}

        def asset(name):
            return local.Asset(file=name, bytes=len(payloads[name]), sha256=digest(payloads[name]))

        bundle = local.Bundle(
            precision="int8",
            dimensions=512,
            sha256=digest(full),
            parts=[asset("first"), asset("second")],
            files={"model.himg": digest(b"weights")},
        )
        catalog = local.Catalog(engines={"fixture": asset("engine")}, models={"test": bundle})

        def download(method, url, **kwargs):
            self.assertTrue(url.startswith(local.BASE))
            data = payloads[url.split("/")[-1]]
            return httpx.Client(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, content=data))
            ).stream(method, url)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp)),
            patch.object(local, "catalog", return_value=catalog),
            patch.object(local, "target", return_value="fixture"),
            patch.object(httpx, "stream", side_effect=download) as calls,
        ):
            binary, directory, _ = local.install("test")
            self.assertEqual(calls.call_count, 3)
            self.assertEqual((directory / "model.himg").read_bytes(), b"weights")
            self.assertFalse((directory.parent / "ignored").exists())
            local.install("test")
            self.assertEqual(calls.call_count, 3)
            binary.write_bytes(b"broken")
            local.install("test")
            self.assertEqual(calls.call_count, 4)
            self.assertEqual(binary.read_bytes(), b"engine")
            (directory / "model.himg").unlink()
            payloads["first"] = b"corrupt"
            with self.assertRaises(QuoteMemError):
                local.install("test")
            self.assertFalse((directory / "model.himg").exists())


if __name__ == "__main__":
    unittest.main()
