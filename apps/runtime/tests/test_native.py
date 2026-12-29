import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import aiohttp
from aiohttp import web
from agw.backend import Context
from agw.native import create, Freehand, OpenCode, Kimi, freehand_options


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def context(self, agent, sid=None):
        return Context(agent, Path("/tmp"), Path("/tmp"), "/unused", {}, session_id=sid)

    def test_factory(self):
        for key, cls in (
            ("freehand", Freehand),
            ("opencode", OpenCode),
            ("kimi", Kimi),
        ):
            self.assertIsInstance(create(self.context(key)), cls)
        with self.assertRaises(ValueError):
            create(self.context("unknown"))

    async def serve(self, app):
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.addAsyncCleanup(runner.cleanup)
        return "http://127.0.0.1:" + str(site._server.sockets[0].getsockname()[1])

    async def test_opencode_stream_and_deny(self):
        stream_ready = asyncio.Event()
        events = asyncio.Queue()
        replies = []
        app = web.Application()

        async def session(req):
            return web.json_response({"id": "s"})

        async def stream(req):
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(req)
            stream_ready.set()
            while True:
                item = await events.get()
                await resp.write(("data: " + json.dumps(item) + "\n\n").encode())
                if item["type"] == "session.idle":
                    break
            return resp

        async def prompt(req):
            await stream_ready.wait()
            for typ, props in [
                (
                    "message.updated",
                    {"info": {"id": "u", "role": "user", "sessionID": "s"}},
                ),
                (
                    "message.part.updated",
                    {
                        "part": {
                            "id": "up",
                            "messageID": "u",
                            "sessionID": "s",
                            "type": "text",
                            "text": "user secret",
                        }
                    },
                ),
                (
                    "message.part.delta",
                    {
                        "sessionID": "s",
                        "messageID": "u",
                        "partID": "up",
                        "field": "text",
                        "delta": "echo",
                    },
                ),
                (
                    "message.updated",
                    {"info": {"id": "a", "role": "assistant", "sessionID": "s"}},
                ),
                (
                    "message.part.updated",
                    {
                        "part": {
                            "id": "rp",
                            "messageID": "a",
                            "sessionID": "s",
                            "type": "reasoning",
                            "text": "private reasoning",
                        }
                    },
                ),
                (
                    "message.part.delta",
                    {
                        "sessionID": "s",
                        "messageID": "a",
                        "partID": "rp",
                        "field": "text",
                        "delta": "private",
                    },
                ),
                (
                    "message.part.updated",
                    {
                        "part": {
                            "id": "ap",
                            "messageID": "a",
                            "sessionID": "s",
                            "type": "text",
                            "text": "",
                        }
                    },
                ),
                (
                    "message.part.delta",
                    {
                        "sessionID": "s",
                        "messageID": "a",
                        "partID": "ap",
                        "field": "text",
                        "delta": "hello",
                    },
                ),
                (
                    "message.part.updated",
                    {
                        "part": {
                            "id": "ap",
                            "messageID": "a",
                            "sessionID": "s",
                            "type": "text",
                            "text": "hello",
                        }
                    },
                ),
                *[
                    (
                        "message.part.updated",
                        {
                            "part": {
                                "id": "tp",
                                "callID": "t",
                                "messageID": "a",
                                "sessionID": "s",
                                "type": "tool",
                                "tool": "bash",
                                "state": {
                                    "status": "running",
                                    "input": {"command": "ls"},
                                },
                            }
                        },
                    )
                ]
                * 2,
                (
                    "message.part.updated",
                    {
                        "part": {
                            "id": "tp",
                            "callID": "t",
                            "messageID": "a",
                            "sessionID": "s",
                            "type": "tool",
                            "state": {"status": "completed", "output": "ok"},
                        }
                    },
                ),
                (
                    "permission.asked",
                    {
                        "sessionID": "s",
                        "id": "p",
                        "permission": "bash",
                        "patterns": ["ls"],
                    },
                ),
            ]:
                await events.put({"type": typ, "properties": props})
            return web.Response(status=204)

        async def reply(req):
            replies.append(await req.json())
            await events.put({"type": "session.idle", "properties": {"sessionID": "s"}})
            return web.json_response(True)

        app.router.add_post("/session", session)
        app.router.add_get("/event", stream)
        app.router.add_post("/session/s/prompt_async", prompt)
        app.router.add_post("/permission/p/reply", reply)
        b = OpenCode(self.context("opencode"))
        b.base = await self.serve(app)
        b.http = aiohttp.ClientSession()
        emitted = []

        async def emit(e):
            emitted.append(e)

        async def approve(e):
            return False

        try:
            await asyncio.wait_for(b.run("test", emit, approve), 5)
            self.assertEqual(replies, [{"reply": "reject"}])
            self.assertEqual(
                [e["delta"] for e in emitted if e["type"] == "text"], ["hello"]
            )
            self.assertEqual(sum(e["type"] == "tool_start" for e in emitted), 1)
            self.assertEqual(sum(e["type"] == "tool_end" for e in emitted), 1)
        finally:
            await b.close()

    async def test_kimi_manual_and_steer(self):
        b = Kimi(self.context("kimi", "s"))
        b.request = AsyncMock(return_value={})
        b.active = True
        await b.steer("followup")
        calls = b.request.await_args_list
        self.assertEqual(calls[0].kwargs["json"]["permission_mode"], "manual")
        self.assertEqual(calls[1].args[1], "/sessions/s/prompts::steer")
        self.assertEqual(
            calls[0].kwargs["json"]["prompt_id"],
            calls[1].kwargs["json"]["prompt_ids"][0],
        )

    async def test_freehand_no_steer_when_idle(self):
        b = Freehand(self.context("freehand"))
        with self.assertRaises(RuntimeError):
            await b.steer("followup")
        await b.close()

    def test_freehand_compaction_requires_explicit_chat_opt_in(self):
        ctx = self.context("freehand")
        ctx.options = {
            "provider": "openai-chat",
            "model": "mistral-5-nano",
            "context_window": 262144,
            "max_output_tokens": 16384,
        }
        self.assertNotIn("compaction", freehand_options(ctx))
        ctx.options["compaction_reserve_tokens"] = 32768
        opts = freehand_options(ctx)
        self.assertNotIn("compaction_reserve_tokens", opts)
        self.assertEqual(opts["compaction"], {
            "enabled": True, "reserve_tokens": 32768, "keep_recent_tokens": 20000,
        })
        self.assertEqual(opts["context_window"] - opts["compaction"]["reserve_tokens"], 224 * 1024)
        ctx.options["provider"] = "openai-responses"
        self.assertNotIn("compaction", freehand_options(ctx))
        del ctx.options["provider"]
        self.assertNotIn("compaction", freehand_options(ctx))

    def test_freehand_compaction_validates_token_budgets(self):
        ctx = self.context("freehand")
        ctx.options = {
            "provider": "openai-chat",
            "context_window": 262144,
            "max_output_tokens": 16384,
        }
        for reserve in (True, "32768", 32768.0, -1, 0, 8192, 16384, 262144, 262145):
            ctx.options["compaction_reserve_tokens"] = reserve
            with self.subTest(reserve=reserve), self.assertRaisesRegex(ValueError, "compaction"):
                freehand_options(ctx)
        ctx.options["compaction_reserve_tokens"] = 32768
        for key in ("context_window", "max_output_tokens"):
            value = ctx.options.pop(key)
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, "compaction"):
                freehand_options(ctx)
            ctx.options[key] = value

    def test_freehand_provider_validation(self):
        ctx = self.context("freehand")
        ctx.env["OPENAI_API_KEY"] = "secret"
        ctx.options = {
            "provider": "openai-responses",
            "api_key_env": "OPENAI_API_KEY",
            "api_base": "https://example.com/v1",
            "model": "example",
        }
        opts = freehand_options(ctx)
        self.assertEqual(opts["auth"], "api_key")
        self.assertNotIn("secret", json.dumps(opts))
        ctx.options["api_base"] = "https://user:secret@example.com/v1"
        with self.assertRaises(ValueError):
            freehand_options(ctx)
        ctx.options = {"api_key_env": "MISSING_API_KEY"}
        with self.assertRaises(ValueError):
            freehand_options(ctx)
