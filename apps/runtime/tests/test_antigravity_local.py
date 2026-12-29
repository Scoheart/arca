"""Antigravity CLI integration using a loopback Gemini endpoint."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web

from agw import cli_backends
from agw.config import Profile, mkdir


class GeminiStub:
    def __init__(self):
        self.requests = []

    @staticmethod
    def configure(ctx, port):
        settings = Path(ctx.env["HOME"]) / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"modelProvider": "gemini"}))
        for key in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            ctx.env.pop(key, None)
        ctx.env.update(
            GEMINI_API_KEY="dummy-local-test",
            GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{port}",
        )
        ctx.prefix = (
            *ctx.prefix[:2],
            ctx.prefix[2]
            + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))',
        )
        return ctx

    async def generate(self, request):
        if request.method != "POST":
            return web.json_response({"models": []})
        body = await request.json()
        contents = json.dumps(body.get("contents", []))
        markers = (
            "reply-marker-one",
            "reply-marker-two",
            "reply-marker-three",
        )
        self.requests.append(tuple(marker in contents for marker in markers))
        reply = markers[min(len(self.requests) - 1, 2)]
        result = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [{"text": reply}],
                    },
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 1,
                "candidatesTokenCount": 2,
                "totalTokenCount": 3,
            },
        }
        if "stream" in request.path.lower():
            return web.Response(
                text="data: " + json.dumps(result) + "\n\n",
                content_type="text/event-stream",
            )
        return web.json_response(result)


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("agy"), "macOS and agy required"
)
class AntigravityLocal(unittest.IsolatedAsyncioTestCase):
    async def test_local_gemini_conversation(self):
        with tempfile.TemporaryDirectory(prefix="agw-agy-local-") as td:
            base = Path(td).resolve()
            root = base / "project"
            root.mkdir()
            import agw.config as config

            with (
                patch.object(config, "HOME", base / "gateway"),
                patch.dict(os.environ, {"AGW_HOME": str(base / "gateway")}),
            ):
                stub = GeminiStub()
                requests = stub.requests

                app = web.Application()
                app.router.add_route("*", "/{tail:.*}", stub.generate)
                runner = web.AppRunner(app)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                port = site._server.sockets[0].getsockname()[1]
                backends = []
                try:
                    state = mkdir(base / "gateway/workers/antigravity/threads/test")
                    profile = Profile(
                        "antigravity",
                        "antigravity",
                        "Antigravity",
                        shutil.which("agy"),
                        root,
                        ("",),
                        {},
                    )
                    ctx = profile.context(
                        {"cwd": str(root), "model": "antigravity/default"}, state, None
                    )
                    stub.configure(ctx, port)
                    backend = cli_backends.create(ctx)
                    backends.append(backend)
                    events = []

                    async def emit(event):
                        events.append(event)

                    async def approve(event):
                        return False

                    await asyncio.wait_for(backend.run("first", emit, approve), 20)
                    self.assertIsNotNone(backend.proc)
                    pid = backend.proc.pid
                    await asyncio.wait_for(backend.run("second", emit, approve), 20)
                    self.assertEqual(backend.proc.pid, pid)
                    self.assertTrue(requests)
                    self.assertIn(
                        "reply-marker-one",
                        "".join(
                            e.get("delta", "") for e in events if e["type"] == "text"
                        ),
                    )
                    sid = next(e["id"] for e in events if e["type"] == "session")
                    await backend.close()
                    ctx.session_id = sid
                    resumed = cli_backends.create(ctx)
                    backends.append(resumed)
                    events.clear()
                    await asyncio.wait_for(resumed.run("third", emit, approve), 20)
                    self.assertNotEqual(resumed.proc.pid, pid)
                    self.assertIn(
                        "reply-marker-three",
                        "".join(
                            e.get("delta", "") for e in events if e["type"] == "text"
                        ),
                    )
                    self.assertGreaterEqual(len(requests), 3)
                    self.assertTrue(
                        requests[2][0] and requests[2][1],
                        "Resumed request must include both prior replies",
                    )
                finally:
                    for backend in backends:
                        await backend.close()
                    await runner.cleanup()
