"""Real Claude SDK/CLI against a loopback-only synthetic Anthropic endpoint."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web
from agw import config, engine
from agw.cli_backends import SDKBackend

try:
    from . import native_conversation as mobile_native
except ImportError:
    import native_conversation as mobile_native

BASE = Path(__file__).resolve().parents[1]
CLAUDE = BASE / "sdk/node_modules/@anthropic-ai/claude-agent-sdk-darwin-arm64/claude"


def event(name, data):
    return (
        "event: " + name + "\ndata: " + json.dumps(dict(type=name, **data)) + "\n\n"
    ).encode()


class Anthropic:
    def __init__(self):
        self.calls = 0
        self.resumed = False

    async def messages(self, request):
        body = await request.json()
        self.calls += 1
        messages = body.get("messages", [])
        if '"again"' in json.dumps(messages) and len(messages) >= 3:
            self.resumed = True
        has_result = any(
            isinstance(m.get("content"), list)
            and any(
                isinstance(b, dict) and b.get("type") == "tool_result"
                for b in m["content"]
            )
            for m in body.get("messages", [])
        )
        if not body.get("stream"):
            return web.json_response(
                {
                    "type": "message",
                    "id": "msg_mock",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [{"type": "text", "text": "done"}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 10, "output_tokens": 3},
                }
            )
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        msg = {
            "id": "msg_mock",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 0},
        }
        frames = [event("message_start", {"message": msg})]
        if not has_result and self.calls == 1:
            frames += [
                event(
                    "content_block_start",
                    {
                        "index": 0,
                        "content_block": {
                            "type": "tool_use",
                            "id": "toolu_mock",
                            "name": "Bash",
                            "input": {},
                        },
                    },
                ),
                event(
                    "content_block_delta",
                    {
                        "index": 0,
                        "delta": {
                            "type": "input_json_delta",
                            "partial_json": json.dumps(
                                {"command": "printf test > marker.txt"}
                            ),
                        },
                    },
                ),
            ]
            reason = "tool_use"
        else:
            frames += [
                event(
                    "content_block_start",
                    {"index": 0, "content_block": {"type": "text", "text": ""}},
                ),
                event(
                    "content_block_delta",
                    {"index": 0, "delta": {"type": "text_delta", "text": "done"}},
                ),
            ]
            reason = "end_turn"
        frames += [
            event("content_block_stop", {"index": 0}),
            event(
                "message_delta",
                {
                    "delta": {"stop_reason": reason, "stop_sequence": None},
                    "usage": {"output_tokens": 3},
                },
            ),
            event("message_stop", {}),
        ]
        for frame in frames:
            await response.write(frame)
        await response.write_eof()
        return response

    async def count(self, request):
        return web.json_response({"input_tokens": 10})


async def anthropic_endpoint():
    fake = Anthropic()
    app = web.Application()
    app.router.add_post("/v1/messages", fake.messages)
    app.router.add_post("/v1/messages/count_tokens", fake.count)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return fake, runner, site._server.sockets[0].getsockname()[1]


@unittest.skipUnless(
    sys.platform == "darwin"
    and CLAUDE.is_file()
    and Path("/usr/bin/sandbox-exec").exists(),
    "Requires macOS sandbox and installed SDK native Claude",
)
class ClaudeLocalTest(unittest.IsolatedAsyncioTestCase):
    async def test_stream_approval_and_resume(self):
        with tempfile.TemporaryDirectory(prefix="agw-claude-") as temp:
            home = Path(temp).resolve()
            root = home / "project"
            root.mkdir()
            state = home / "state"
            state.mkdir()
            fake, runner, port = await anthropic_endpoint()
            try:
                # No access to the operator's home, settings, credentials or network.
                with patch.object(config, "HOME", home / "gateway"):
                    profile = config.Profile(
                        "claude",
                        "claude",
                        "Claude",
                        str(CLAUDE),
                        root,
                        ("claude/default",),
                        {},
                    )
                    ctx = profile.context(
                        {"cwd": str(root), "model": "claude/default"}, state, None
                    )
                ctx.env.update(
                    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}",
                    ANTHROPIC_AUTH_TOKEN="synthetic-only",
                    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                    DISABLE_TELEMETRY="1",
                    DISABLE_AUTOUPDATER="1",
                )
                # Permit outbound connections only to loopback. No DNS or external egress.
                prefix = list(ctx.prefix)
                prefix[-1] += (
                    '\n(deny network*)\n(allow network-outbound (remote ip "localhost:*"))'
                )
                ctx.prefix = tuple(prefix)
                backend = SDKBackend(ctx)
                events, approvals = [], []

                async def emit(e):
                    events.append(e)

                async def approve(req):
                    approvals.append(req)
                    return False

                await asyncio.wait_for(backend.run("test", emit, approve), 60)
                ids = [e["id"] for e in events if e["type"] == "session"]
                self.assertTrue(ids, "No native session ID")
                self.assertTrue(approvals, "No approval request")
                self.assertTrue(
                    any(e["type"] == "text" for e in events), "No streamed text"
                )
                self.assertTrue(
                    any(e["type"] == "tool_start" for e in events), "No tool event"
                )
                self.assertFalse((root / "marker.txt").exists())
                ctx.session_id = ids[-1]
                events.clear()
                await asyncio.wait_for(backend.run("again", emit, approve), 60)
                self.assertTrue(
                    any(e["type"] == "text" for e in events), "No resumed text"
                )
                self.assertGreaterEqual(fake.calls, 3)
                self.assertTrue(fake.resumed, "Native history was not restored")
            finally:
                await runner.cleanup()

    async def test_mobile_first_send_and_resume(self):
        temp = tempfile.TemporaryDirectory(prefix="agw-claude-mobile-")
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
        fake, runner, port = await anthropic_endpoint()
        self.addAsyncCleanup(runner.cleanup)
        profile = config.Profile(
            "claude", "claude", "Claude", str(CLAUDE), project, ("claude/default",), {}
        )

        def native_worker(ctx):
            ctx.env.update(
                ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}",
                ANTHROPIC_AUTH_TOKEN="synthetic-only",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                DISABLE_TELEMETRY="1",
                DISABLE_AUTOUPDATER="1",
            )
            mobile_native.loopback_only(ctx)
            return SDKBackend(ctx)

        host = engine.Host(
            SimpleNamespace(limit=2, approval=5, idle=60),
            profile,
            "test",
            {},
            native_worker,
        )
        try:
            approvals = await mobile_native.conversation(self, host, home)
            self.assertTrue(approvals, "No approval request")
            self.assertTrue(fake.resumed, "Native history was not restored")
            self.assertFalse(any(base.rglob("marker.txt")))
        finally:
            await host.close()
