"""Local-only integration smoke tests. Requires installed native CLIs on macOS."""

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
from agw.native import Freehand, Kimi, OpenCode
from agw.config import Profile, mkdir

try:
    from . import native_conversation as mobile_native
except ImportError:
    import native_conversation as mobile_native


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "native sandbox required")
class LocalWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if sys.platform == "linux" and not self._testMethodName.startswith("test_freehand_"):
            self.skipTest("Linux only supports Freehand")
        self.tmp = tempfile.TemporaryDirectory(prefix="agw-local-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.envpatch = patch.dict(os.environ, {"AGW_HOME": str(self.base / "gateway")})
        self.envpatch.start()
        self.addCleanup(self.envpatch.stop)
        # config.HOME is determined at import time. Use a scoped override.
        import agw.config as config

        self.homepatch = patch.object(config, "HOME", self.base / "gateway")
        self.homepatch.start()
        self.addCleanup(self.homepatch.stop)

    def backend(self, key, cls, options=None, *, model=""):
        command = shutil.which(key)
        if not command:
            self.skipTest(key + " unavailable")
        state = mkdir(self.base / "gateway" / "workers" / key / "threads" / "test")
        profile = Profile(key, key, key, command, self.root, (model,), options or {})
        ctx = profile.context(
            {"cwd": str(self.root), "model": profile.default}, state, None
        )
        if sys.platform == "linux":
            return cls(ctx)  # network namespace with a single local model bridge
        # Deny outbound connections except to the local fake model.
        ctx.prefix = (
            *ctx.prefix[:2],
            ctx.prefix[2]
            + '\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:*"))',
        )
        return cls(ctx)

    def test_freehand_local_context_on_legacy_resume(self):
        from types import SimpleNamespace
        from agw.freehand_worker import bind_local_model
        from agw.native import freehand_options

        opts = {
            "provider": "openai-chat",
            "api_base": "http://127.0.0.1:18089/v1",
            "auth": "none",
            "context_window": 32768,
            "max_output_tokens": 8192,
            "model_capabilities": {
                "q4": {"thinking_budgets": {"high": 1024}, "context_window": 262144},
                "q8": {"thinking_budgets": {"high": 1024}},
            },
        }
        for model, window, reserve, tail in [
            ("q4", 262144, 65536, 20000), ("q8", 32768, 16384, 4096)
        ]:
            overrides = freehand_options(SimpleNamespace(model=model, options=opts))
            agent = SimpleNamespace(provider=SimpleNamespace(name="openai-chat"),
                                    cfg=dict(overrides, context_window=12345))
            bind_local_model(SimpleNamespace(agent=agent), overrides)
            self.assertEqual(agent.cfg["context_window"], window)
            self.assertEqual(agent.cfg["compaction"], {
                "enabled": True, "reserve_tokens": reserve, "keep_recent_tokens": tail,
            })

    async def test_freehand_context_recovery(self):
        from agw.backend import FreehandTurnError

        requests, events = [], []

        async def chat(request):
            body = await request.json()
            requests.append(body)
            if len(requests) == 4:
                return web.json_response({"error": {
                    "message": "maximum context length exceeded SECRET_PROVIDER_BODY",
                    "code": "context_length_exceeded",
                }}, status=400)
            chunk = {
                "model": "fake",
                "choices": [{"index": 0, "delta": {"content": "summary or answer"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 32068 if len(requests) == 1 else 8, "completion_tokens": 5},
            }
            return web.Response(text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n",
                                content_type="text/event-stream")

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        options = {
            "provider": "openai-chat",
            "api_base": f"http://127.0.0.1:{port}/v1",
            "auth": "none",
            "max_output_tokens": 8192,
            "context_window": 262144,
            "model_capabilities": {
                "fake": {"thinking_budgets": {"high": 1024}, "default_effort": "high", "context_window": 32768}
            },
        }

        async def emit(e):
            events.append(e)

        async def deny(_):
            self.fail("unexpected tool")

        worker = self.backend("freehand", Freehand, options, model="fake")
        self.addAsyncCleanup(worker.close)
        await asyncio.wait_for(worker.run("first " * 1000, emit, deny), 20)
        sid = worker.sid
        await worker.close()
        worker = self.backend("freehand", Freehand, options, model="fake")
        self.addAsyncCleanup(worker.close)
        worker.sid = sid
        await asyncio.wait_for(worker.run("next " * 4000, emit, deny), 20)
        self.assertEqual(worker.sid, sid)
        self.assertEqual(len(requests), 3)
        self.assertFalse(requests[1].get("tools"))
        self.assertIn("context/compacted", [e.get("stage") for e in events])
        self.assertNotIn("first " * 100, str(requests[2]))
        self.assertIn("next " * 200, str(requests[2]))
        await worker.close()
        # Large window should not auto-compact the same small tail.
        options["model_capabilities"]["fake"]["context_window"] = 262144
        worker = self.backend("freehand", Freehand, options, model="fake")
        self.addAsyncCleanup(worker.close)
        with self.assertRaises(FreehandTurnError) as caught:
            await asyncio.wait_for(worker.run("new session", emit, deny), 20)
        self.assertEqual(caught.exception.reason, "context_full")
        self.assertEqual(caught.exception.status, 400)
        self.assertNotIn("SECRET_PROVIDER_BODY", str(events) + str(caught.exception))
        self.assertEqual(len(requests), 4)

    async def test_freehand_approval_and_resume(self):
        requests = []

        async def chat(request):
            requests.append(True)
            await request.json()
            is_tool = len(requests) % 2 == 0
            if is_tool:
                delta = {"content": "finished"}
                finish = "stop"
            else:
                delta = {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_test",
                            "type": "function",
                            "function": {
                                "name": "bash",
                                "arguments": json.dumps(
                                    {
                                        "command": "printf approved > marker",
                                        "description": "Write test marker",
                                    }
                                ),
                            },
                        }
                    ]
                }
                finish = "tool_calls"
            chunk = {
                "model": "fake",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
            return web.Response(
                text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        options = {
            "provider": "openai-chat",
            "api_base": f"http://127.0.0.1:{port}/v1",
            "api_key_env": "OPENAI_API_KEY",
            "model": "fake",
        }
        b = self.backend("freehand", Freehand, options)
        b.ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
        self.addAsyncCleanup(b.close)
        events, approvals = [], []
        allow = False

        async def emit(e):
            events.append(e)

        async def approve(e):
            approvals.append(e)
            return allow

        try:
            await asyncio.wait_for(b.run("deny test", emit, approve), 12)
        except TimeoutError:
            self.fail(
                f"Timed out: requests={len(requests)} events={[(e.get('type'), e.get('text') if e.get('type') == 'progress' else '') for e in events[:15]]} approvals={len(approvals)}"
            )
        self.assertFalse((self.root / "marker").exists())
        self.assertTrue(approvals)
        self.assertIn("finished", "".join(e.get("delta", "") for e in events))
        sid = b.sid
        await b.close()
        b2 = self.backend("freehand", Freehand, options)
        b2.ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
        b2.sid = sid
        self.addAsyncCleanup(b2.close)
        allow = True
        events.clear()
        approvals.clear()
        await asyncio.wait_for(b2.run("allow test", emit, approve), 30)
        self.assertEqual((self.root / "marker").read_text(), "approved")
        self.assertTrue(approvals)
        self.assertEqual(b2.sid, sid)
        self.assertIn("finished", "".join(e.get("delta", "") for e in events))

    async def test_freehand_cancel_owned_worker(self):
        received, release = asyncio.Event(), asyncio.Event()

        async def chat(request):
            await request.read()
            received.set()
            await release.wait()
            return web.Response(
                text="data: [DONE]\n\n", content_type="text/event-stream"
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        b = self.backend(
            "freehand",
            Freehand,
            {
                "provider": "openai-chat",
                "api_base": f"http://127.0.0.1:{port}/v1",
                "api_key_env": "OPENAI_API_KEY",
                "model": "fake",
            },
        )
        b.ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
        self.addAsyncCleanup(b.close)

        async def emit(event):
            pass

        async def approve(event):
            return False

        task = asyncio.create_task(b.run("cancel test", emit, approve))
        try:
            await asyncio.wait_for(received.wait(), 10)
            await b.cancel()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
            self.assertIsNone(b.proc)
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def opencode_endpoint(self):
        requests = []

        async def chat(request):
            requests.append(await request.json())
            base = {
                "id": "local-test",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "fake",
            }
            chunks = [
                dict(
                    base,
                    choices=[
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": "hello "},
                            "finish_reason": None,
                        }
                    ],
                ),
                dict(
                    base,
                    choices=[
                        {
                            "index": 0,
                            "delta": {"content": "world"},
                            "finish_reason": None,
                        }
                    ],
                ),
                dict(
                    base, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]
                ),
            ]
            return web.Response(
                text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                + "data: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        return port, requests

    async def test_opencode_mock_stream_resume(self):
        port, requests = await self.opencode_endpoint()
        opts = {
            "provider": "gateway",
            "api_base": f"http://127.0.0.1:{port}/v1",
            "api_key_env": "OPENAI_API_KEY",
        }
        b = self.backend("opencode", OpenCode, opts)
        b.ctx.model = "gateway/fake"
        b.ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
        self.addAsyncCleanup(b.close)
        events = []

        async def emit(event):
            events.append(event)

        async def approve(event):
            return False

        await asyncio.wait_for(b.run("first", emit, approve), 30)
        self.assertIn(
            "hello world",
            "".join(e.get("delta", "") for e in events if e["type"] == "text"),
        )
        sid = b.sid
        await b.close()
        b2 = self.backend("opencode", OpenCode, opts)
        b2.ctx.model = "gateway/fake"
        b2.ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
        b2.sid = sid
        self.addAsyncCleanup(b2.close)
        events.clear()
        await asyncio.wait_for(b2.run("second", emit, approve), 30)
        self.assertEqual(b2.sid, sid)
        self.assertIn(
            "hello world",
            "".join(e.get("delta", "") for e in events if e["type"] == "text"),
        )
        self.assertEqual(len(requests), 2)
        self.assertTrue(
            any(
                sum(m.get("role") == "user" for m in r.get("messages", [])) >= 2
                for r in requests
            ),
            "Resumed request must contain prior conversation",
        )

    async def test_opencode_mobile_first_send_and_resume(self):
        await self.http_mobile("opencode", "gateway/fake")

    async def test_kilo_mobile_first_send_and_resume(self):
        await self.http_mobile("kilo", "gateway/fake")

    async def test_qwen_mobile_first_send_and_resume(self):
        await self.http_mobile("qwen", "fake")

    async def http_mobile(self, kind, model):
        from types import SimpleNamespace
        from agw import config, engine

        port, requests = await self.opencode_endpoint()
        home = self.base / "home"
        home.mkdir()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "AGW_HOME": str(self.base / "gateway"),
                    "CODEX_HOME": str(home / "codex"),
                    "PATH": os.environ["PATH"],
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(engine, "HOME", self.base / "gateway"))
        command = shutil.which(kind)
        if not command:
            self.skipTest(kind + " unavailable")
        options = {
            "provider": "gateway",
            "api_base": f"http://127.0.0.1:{port}/v1",
            "api_key_env": "OPENAI_API_KEY",
        }
        profile = config.Profile(
            kind,
            kind,
            kind,
            command,
            self.root,
            (model,),
            options if kind != "qwen" else {},
        )

        def native_worker(ctx):
            ctx.env["OPENAI_API_KEY"] = "synthetic-only"
            if kind == "qwen":
                ctx.env.update(OPENAI_BASE_URL=options["api_base"], OPENAI_MODEL=model)
            mobile_native.loopback_only(ctx)
            return engine.create(ctx)

        host = engine.Host(
            SimpleNamespace(limit=2, approval=5, idle=60),
            profile,
            "test",
            {},
            native_worker,
        )
        try:
            await mobile_native.conversation(self, host, home)
            self.assertEqual(len(requests), 2)
            self.assertTrue(
                any(
                    sum(m.get("role") == "user" for m in req.get("messages", [])) >= 2
                    for req in requests
                )
            )
        finally:
            await host.close()

    async def test_opencode_empty_session(self):
        b = self.backend("opencode", OpenCode)
        self.addAsyncCleanup(b.close)
        await b.start()
        session = await b.request("POST", "/session", json={})
        info = await b.request("GET", "/session/" + session["id"])
        self.assertEqual(info["id"], session["id"])

    async def test_kimi_empty_session(self):
        b = self.backend("kimi", Kimi)
        self.addAsyncCleanup(b.close)
        await b.start()
        session = await b.request(
            "POST", "/sessions", json={"metadata": {"cwd": str(self.root)}}
        )
        sid = session.get("data", session)["id"]
        info = await b.request("GET", "/sessions/" + sid)
        self.assertEqual(info.get("data", info)["id"], sid)
