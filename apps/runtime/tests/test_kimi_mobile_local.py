"""Real Kimi CLI integration with a synthetic loopback model and isolated home."""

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
from agw.native import Kimi

try:
    from . import mobile_scenario as mobile
    from . import native_conversation as native
except ImportError:
    import mobile_scenario as mobile
    import native_conversation as native


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("kimi"),
    "macOS and Kimi CLI are required",
)
class KimiMobileLocal(unittest.IsolatedAsyncioTestCase):
    async def test_real_first_send_and_resume(self):
        temp = tempfile.TemporaryDirectory(prefix="agw-kimi-mobile-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        home, gateway, project, tmp = (
            base / p for p in ("home", "gateway", "project", "tmp")
        )
        for path in (home, gateway, project, tmp):
            path.mkdir()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "AGW_HOME": str(gateway),
                    "CODEX_HOME": str(home / "codex"),
                    "TMPDIR": str(tmp),
                    "PATH": os.environ["PATH"],
                    "LANG": "en_US.UTF-8",
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(config, "HOME", gateway))
        self.enterContext(patch.object(engine, "HOME", gateway))
        requests = []

        async def model(request):
            if request.method != "POST" or request.path != "/v1/chat/completions":
                return web.Response(status=404)
            body = await request.json()
            messages = body.get("messages", [])
            requests.append(
                tuple(
                    any(marker in str(m.get("content", "")) for m in messages)
                    for marker in ("first-marker", "second-marker")
                )
            )
            common = {
                "id": "synthetic",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "test",
            }
            chunks = [
                dict(
                    common,
                    choices=[
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": "synthetic reply",
                            },
                            "finish_reason": None,
                        }
                    ],
                ),
                dict(
                    common, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]
                ),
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
        profile = config.Profile(
            "kimi",
            "kimi",
            "Kimi",
            shutil.which("kimi"),
            project,
            ("synthetic/test",),
            {},
        )

        def native_worker(ctx):
            # Configure only the isolated per-thread Kimi home.
            kimi_home = ctx.state / "kimi"
            kimi_home.mkdir(exist_ok=True)
            (kimi_home / "config.toml").write_text(
                'default_model = "synthetic/test"\n'
                "[providers.synthetic]\n"
                'type = "openai"\n'
                f'base_url = "http://127.0.0.1:{port}/v1"\n'
                'api_key_env = "SYNTHETIC_MODEL_API_KEY"\n'
                '[models."synthetic/test"]\n'
                'provider = "synthetic"\n'
                'model = "test"\n'
                'protocol = "openai"\n'
                "max_context_size = 8192\n"
            )
            ctx.env["SYNTHETIC_MODEL_API_KEY"] = "synthetic"
            ctx.prefix = (
                *ctx.prefix[:2],
                ctx.prefix[2]
                + '\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:*"))',
            )
            return Kimi(ctx)

        host = engine.Host(
            SimpleNamespace(limit=2, approval=5, idle=60),
            profile,
            "test",
            {},
            native_worker,
        )
        client = native.NativeClient(self, host)
        try:
            model_id = await mobile.select_model(client.rpc)
            cwd = await mobile.prepare_directory(client.rpc, home)
            started = await client.rpc("thread/start", cwd=str(cwd), model=model_id)
            key = started["thread"]["id"]
            for marker in ("first-marker", "second-marker"):
                if marker == "second-marker":
                    await host.release(key)
                    resumed = await client.rpc("thread/resume", threadId=key)
                    self.assertEqual(
                        resumed["thread"]["turns"][0]["status"], "completed"
                    )
                await client.send(
                    key,
                    marker,
                    marker,
                    "never" if marker == "first-marker" else "on-failure",
                    timeout=35,
                )
                self.assertEqual(host.store.turns(key)[-1]["status"], "completed")
            self.assertEqual(requests, [(True, False), (True, True)])
            self.assertTrue(
                any(
                    m.get("method") == "item/agentMessage/delta"
                    and m["params"]["delta"] == "synthetic reply"
                    for m in client.messages
                )
            )
        finally:
            await host.close()
