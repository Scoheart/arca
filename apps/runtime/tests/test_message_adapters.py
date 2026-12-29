"""Native Messages adapters exercised with synthetic subprocesses and loopback."""

import asyncio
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

from agw import catalog, config, engine
from agw.backend import Context, LoginRequired

try:
    from . import mobile_scenario as mobile, native_conversation as native
except ImportError:
    import mobile_scenario as mobile
    import native_conversation as native


STUB = r"""
import json, os, sys, uuid

args = sys.argv[1:]
kind = os.environ["SYNTHETIC_KIND"]
mode = os.environ["SYNTHETIC_MODE"]
trace = os.environ["SYNTHETIC_TRACE"]
def record(value):
    with open(trace, "a") as out:
        out.write(json.dumps(value) + "\n")
def send(value):
    print(json.dumps(value), flush=True)
def read():
    return json.loads(sys.stdin.readline())
record({"args": args})
sid = os.environ["SYNTHETIC_SESSION"]
for flag in ("--session-id", "--resume"):
    if flag in args:
        sid = args[args.index(flag) + 1]
if kind == "qwen":
    init = read()
    send({"type": "control_response", "response": {
        "subtype": "success", "request_id": init["request_id"]}})
    prompt = read()["message"]["content"]
else:
    prompt = sys.stdin.read()
record({"prompt_on_stdin": "synthetic-marker" in prompt})
if mode == "early":
    sys.exit(0)
if mode == "auth":
    send({"type": "error", "message": "authentication required private-secret"})
    sys.exit(1)
if mode == "mismatch":
    sid = str(uuid.uuid4())
send({"type": "system", "subtype": "init", "session_id": sid})
if kind == "qwen":
    send({"type": "control_request", "request_id": "permission-1",
          "request": {"subtype": "can_use_tool", "tool_name": "Bash",
                      "input": {"command": "synthetic"}}})
    decision = read()["response"]["response"]["behavior"]
    record({"permission": decision})
send({"type": "stream_event", "session_id": sid, "event": {
    "type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "private-thinking"}}})
send({"type": "stream_event", "session_id": sid, "event": {
    "type": "content_block_delta", "delta": {"type": "text_delta", "text": "O"}}})
send({"type": "assistant", "session_id": sid, "message": {"content": [
    {"type": "thinking", "thinking": "private-thinking"}, {"type": "text", "text": "OK"}]}})
send({"type": "result", "subtype": "success", "session_id": sid, "result": "OK"})
"""


class MessageAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-messages-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.trace = self.base / "trace.jsonl"
        self.command = self.base / "synthetic-cli"
        self.command.write_text(f"#!{sys.executable}\n" + STUB)
        self.command.chmod(0o700)

    def context(self, kind, mode="normal"):
        return Context(
            agent=kind,
            cwd=self.base,
            state=self.base,
            command=str(self.command),
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(self.base),
                "SYNTHETIC_KIND": kind,
                "SYNTHETIC_MODE": mode,
                "SYNTHETIC_TRACE": str(self.trace),
                "SYNTHETIC_SESSION": "12345678-1234-4234-8234-123456789abc",
            },
        )

    async def test_streams_controls_resume_and_failures(self):
        for kind in ("qwen", "grok"):
            with self.subTest(kind=kind):
                self.trace.unlink(missing_ok=True)
                ctx = self.context(kind)
                backend = catalog.create(ctx)
                events, approvals = [], []

                async def emit(event):
                    events.append(event)

                async def deny(request):
                    approvals.append(True)
                    return False

                await asyncio.wait_for(backend.run("synthetic-marker", emit, deny), 10)
                self.assertEqual(
                    "".join(e["delta"] for e in events if e["type"] == "text"), "OK"
                )
                self.assertNotIn("private-thinking", json.dumps(events))
                self.assertEqual(len(approvals), int(kind == "qwen"))
                self.assertTrue(ctx.session_id)
                events.clear()
                await asyncio.wait_for(backend.run("synthetic-marker", emit, deny), 10)
                self.assertEqual(
                    "".join(e["delta"] for e in events if e["type"] == "text"), "OK"
                )
                rows = [
                    json.loads(line) for line in self.trace.read_text().splitlines()
                ]
                args = [r["args"] for r in rows if "args" in r]
                self.assertEqual(len(args), 2)
                self.assertIn("--resume", args[1])
                self.assertTrue(
                    all("synthetic-marker" not in " ".join(a) for a in args)
                )
                self.assertTrue(
                    all(r["prompt_on_stdin"] for r in rows if "prompt_on_stdin" in r)
                )
                if kind == "qwen":
                    self.assertEqual(
                        [r["permission"] for r in rows if "permission" in r],
                        ["deny", "deny"],
                    )
                else:
                    self.assertTrue(catalog.ADAPTERS[kind].read_only)
                    self.assertIn("MCPTool(*)", args[0])
                    self.assertIn("--no-leader", args[0])
                for mode, error in (
                    ("mismatch", RuntimeError),
                    ("auth", LoginRequired),
                    ("early", RuntimeError),
                ):
                    failed = self.context(kind, mode)
                    if mode == "mismatch":
                        failed.session_id = ctx.session_id
                    with self.assertRaises(error) as raised:
                        await asyncio.wait_for(
                            catalog.create(failed).run("synthetic-marker", emit, deny),
                            10,
                        )
                    self.assertNotIn("private-secret", str(raised.exception))

    @unittest.skipUnless(
        sys.platform == "darwin"
        and shutil.which("grok")
        and Path("/usr/bin/sandbox-exec").is_file(),
        "macOS sandbox and Grok CLI required",
    )
    async def test_grok_real_loopback_mobile_resume(self):
        temp = tempfile.TemporaryDirectory(prefix="agw-grok-mobile-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        home, root, state = (base / n for n in ("home", "project", "gateway"))
        for path in (home, root, state):
            path.mkdir(mode=0o700)
        path_env = os.environ["PATH"]
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PATH": path_env,
                    "HOME": str(home),
                    "AGW_HOME": str(state),
                    "CODEX_HOME": str(home / "codex"),
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(config, "HOME", state))
        self.enterContext(patch.object(engine, "HOME", state))
        requests = []

        async def endpoint(request):
            if request.method == "GET":
                return web.json_response(
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": "synthetic-model",
                                "object": "model",
                                "created": 0,
                                "owned_by": "local",
                            }
                        ],
                    }
                )
            if not request.path.endswith("/chat/completions"):
                return web.json_response(
                    {"error": {"message": "unsupported endpoint"}}, status=400
                )
            body = await request.json()
            messages = json.dumps(body.get("messages", []))
            requests.append(("first-marker" in messages, "second-marker" in messages))
            chunks = []
            for delta, finish in (
                ({"role": "assistant", "content": "synthetic reply"}, None),
                ({}, "stop"),
            ):
                chunk = {
                    "id": "synthetic",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "synthetic-model",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
                chunks.append("data: " + json.dumps(chunk) + "\n\n")
            return web.Response(
                text="".join(chunks) + "data: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", endpoint)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        command = str(Path(shutil.which("grok")).resolve())
        profile = config.Profile(
            "grok", "grok", "Grok", command, root, ("synthetic-model",), {}
        )
        original = config.Profile.context

        def context(profile, *args, **kwargs):
            ctx = original(profile, *args, **kwargs)
            ctx.env.update(
                GROK_MODELS_BASE_URL=f"http://127.0.0.1:{port}/v1",
                XAI_API_KEY="synthetic-local-only",
            )
            native.loopback_only(ctx)
            prefix = list(ctx.prefix)
            prefix[-1] += (
                f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))\n(deny mach-lookup)'
            )
            ctx.prefix = tuple(prefix)
            return ctx

        with patch.object(config.Profile, "context", context):
            host = engine.Host(
                SimpleNamespace(limit=2, approval=5, idle=60),
                profile,
                "test",
                {},
                catalog.create,
            )
            try:
                client = native.NativeClient(self, host)
                model = await mobile.select_model(client.rpc)
                # Grok's gateway workspace is read-only. Select the existing
                # empty root without requesting directory creation.
                metadata = await client.rpc("fs/getMetadata", path=str(root))
                self.assertTrue(metadata["isDirectory"])
                thread = await client.rpc("thread/start", cwd=str(root), model=model)
                key = thread["thread"]["id"]
                await client.send(key, "first", "first-marker")
                worker = host.engines[key]
                ctx = worker.ctx
                args = worker.arguments()
                self.assertEqual(ctx.prefix[0], "/usr/bin/sandbox-exec")
                self.assertIn("--no-leader", args)
                self.assertEqual(args[args.index("--deny") + 1], "MCPTool(*)")
                self.assertNotIn("first-marker", " ".join(args))
                probe = root / "write-probe"
                process = await asyncio.create_subprocess_exec(
                    *ctx.argv("/usr/bin/touch", str(probe)),
                    cwd=root,
                    env=ctx.env,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                self.assertNotEqual(await process.wait(), 0)
                self.assertFalse(probe.exists())
                await host.release(key)
                resumed = await client.rpc("thread/resume", threadId=key)
                self.assertEqual(resumed["thread"]["turns"][0]["status"], "completed")
                await client.send(key, "second", "second-marker")
                self.assertFalse(client.approvals)
                self.assertTrue(any(first and not second for first, second in requests))
                self.assertTrue(any(first and second for first, second in requests))
                self.assertTrue(catalog.ADAPTERS["grok"].read_only)
            finally:
                await host.close()
