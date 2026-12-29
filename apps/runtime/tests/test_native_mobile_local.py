"""Native mobile protocol integration with isolated loopback models."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web

from agw import config, engine

try:
    from . import mobile_scenario as mobile
    from . import native_conversation as native
except ImportError:
    import mobile_scenario as mobile
    import native_conversation as native


class NativeMobileLocal(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        sys.platform == "darwin"
        and Path("/usr/bin/sandbox-exec").is_file()
        and shutil.which("pi"),
        "macOS sandbox and Pi CLI required",
    )
    async def test_pi_mobile_first_send_and_resume(self):
        await self.mobile_first_send_and_resume("pi")

    @unittest.skipUnless(
        sys.platform == "darwin"
        and Path("/usr/bin/sandbox-exec").is_file()
        and shutil.which("gemini"),
        "macOS sandbox and Gemini CLI required",
    )
    async def test_gemini_mobile_first_send_and_resume(self):
        await self.mobile_first_send_and_resume("gemini")

    async def mobile_first_send_and_resume(self, kind):
        self.assertEqual(sys.platform, "darwin", "macOS sandbox is required")
        command = shutil.which(kind)
        self.assertTrue(command, "Native CLI is required")
        temp = tempfile.TemporaryDirectory(prefix=f"agw-{kind}-mobile-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        home, project, state = (base / name for name in ("home", "project", "gateway"))
        for path in (home, project, state):
            path.mkdir()
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(home), "AGW_HOME": str(state)})
        )
        self.enterContext(patch.object(config, "HOME", state))
        self.enterContext(patch.object(engine, "HOME", state))

        requests = []

        async def model(request):
            if request.method != "POST":
                return web.json_response({"models": []})
            if kind == "pi" and request.path != "/v1/chat/completions":
                return web.Response(status=404)
            if kind == "gemini" and "generatecontent" not in request.path.lower():
                return web.Response(status=404)
            body = await request.json()
            # Retain only synthetic markers and counts.
            messages = (
                body.get("messages", []) if kind == "pi" else body.get("contents", [])
            )
            requests.append(
                (
                    any("first-marker" in str(m) for m in messages),
                    any("second-marker" in str(m) for m in messages),
                )
            )
            if kind == "gemini":
                response = {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": "synthetic reply"}],
                            },
                            "finishReason": "STOP",
                            "index": 0,
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 1,
                        "candidatesTokenCount": 1,
                        "totalTokenCount": 2,
                    },
                }
                if "stream" in request.path.lower():
                    return web.Response(
                        text="data: " + json.dumps(response) + "\n\n",
                        content_type="text/event-stream",
                    )
                return web.json_response(response)
            common = {
                "id": "synthetic",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "test",
            }
            chunks = [
                {
                    **common,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": "synthetic reply",
                            },
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    **common,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
            return web.Response(
                text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                + "data: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", model)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        worker_home = state / "workers" / kind
        model_id = "local-test/test" if kind == "pi" else "gemini-2.5-flash"
        if kind == "pi":
            models = worker_home / ".pi" / "agent" / "models.json"
            models.parent.mkdir(parents=True)
            models.write_text(
                json.dumps(
                    {
                        "providers": {
                            "local-test": {
                                "baseUrl": f"http://127.0.0.1:{port}/v1",
                                "api": "openai-completions",
                                "apiKey": "SYNTHETIC_API_KEY",
                                "models": [
                                    {
                                        "id": "test",
                                        "name": "Test",
                                        "reasoning": False,
                                        "input": ["text"],
                                        "cost": {
                                            "input": 0,
                                            "output": 0,
                                            "cacheRead": 0,
                                            "cacheWrite": 0,
                                        },
                                        "contextWindow": 8192,
                                        "maxTokens": 256,
                                    }
                                ],
                            }
                        }
                    }
                )
            )
        else:
            settings = worker_home / ".gemini" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {
                        "security": {
                            "auth": {"selectedType": "gemini-api-key"},
                            "folderTrust": {"enabled": False},
                        }
                    }
                )
            )
        profile = config.Profile(
            kind, kind, "Synthetic", command, project, (model_id,), {}
        )
        original_context = config.Profile.context

        def local_context(p, *args, **kwargs):
            ctx = original_context(p, *args, **kwargs)
            for key in list(ctx.env):
                if "proxy" in key.lower():
                    ctx.env.pop(key)
            ctx.env.update(NO_PROXY="127.0.0.1,localhost")
            if kind == "pi":
                ctx.env["SYNTHETIC_API_KEY"] = "synthetic-local"
            else:
                ctx.env.update(
                    GEMINI_API_KEY="synthetic-local",
                    GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{port}",
                    GEMINI_CLI_TRUST_WORKSPACE="true",
                    CI="true",
                )
            ctx.prefix = (
                *ctx.prefix[:2],
                ctx.prefix[2]
                + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))',
            )
            return ctx

        self.enterContext(patch.object(config.Profile, "context", local_context))
        cfg = SimpleNamespace(limit=4, approval=2, idle=60)
        host = engine.Host(cfg, profile, "test", {})
        connection = native.NativeClient(self, host)
        rpc = connection.rpc

        async def send(key, marker):
            before = connection.text()
            await connection.send(key, marker, marker, timeout=30)
            self.assertGreater(len(connection.text()), len(before))

        try:
            self.assertEqual(await mobile.select_model(rpc), model_id)
            alias = await mobile.prepare_directory(rpc, home, leaf="slug")
            thread = (await rpc("thread/start", cwd=str(alias)))["thread"]
            key = thread["id"]
            self.assertFalse((home / "Documents").exists())
            self.assertEqual(list(project.iterdir()), [])
            await host.handle(
                connection,
                {
                    "id": "readonly-project",
                    "method": "fs/createDirectory",
                    "params": {"path": str(project / "not-allowed")},
                },
            )
            denied = next(
                m for m in connection.messages if m.get("id") == "readonly-project"
            )
            self.assertIn("error", denied)
            self.assertFalse((project / "not-allowed").exists())
            await send(key, "first-marker")
            self.assertTrue(connection.text())
            self.assertTrue(requests[0][0])
            await host.close()
            host = engine.Host(cfg, profile, "test", {})
            connection.host = host
            resumed = await rpc("thread/resume", threadId=key)
            self.assertTrue(resumed["thread"]["turns"])
            await send(key, "second-marker")
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(requests[-1], (True, True))
            self.assertEqual(list(project.iterdir()), [])
        finally:
            if not host.closed:
                await host.close()
