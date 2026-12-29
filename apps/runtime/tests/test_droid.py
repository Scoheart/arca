"""Synthetic stream-jsonrpc peer exercising the real Droid adapter."""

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
from agw.backend import Context, LoginRequired
from agw.droid import Droid

try:
    from .native_conversation import conversation
except ImportError:
    from native_conversation import conversation


PEER = r"""
import json, os, sys

def send(value):
    value.update(jsonrpc="2.0", factoryApiVersion="1.0.0", factoryProtocolVersion="1.406.0")
    print(json.dumps(value), flush=True)

def notice(value):
    send(dict(type="notification", method="droid.session_notification",
              params=dict(sessionId="synthetic-session", notification=value)))

for line in sys.stdin:
    msg = json.loads(line)
    with open(os.environ["SYNTHETIC_LOG"], "a") as f:
        f.write(json.dumps({"type": msg.get("type"), "method": msg.get("method"),
                            "params": msg.get("params") if msg.get("method") in (
                                "droid.initialize_session", "droid.load_session",
                                "droid.update_session_settings", "droid.list_models") else None,
                            "result": msg.get("result"), "error": msg.get("error"),
                            "argv": sys.argv[1:]}) + "\n")
    if msg.get("type") == "response":
        if msg.get("id") == "permission":
            notice(dict(type="tool_result", toolUseId="tool-1", content="denied", isError=True))
            notice(dict(type="assistant_text_delta", messageId="m", blockIndex=0, textDelta="synthetic reply"))
            notice(dict(type="assistant_text_complete", messageId="m", blockIndex=0))
            notice(dict(type="agent_turn_completed", reason="completed",
                        tokenUsage=dict(inputTokens=1,outputTokens=1,cacheCreationTokens=0,
                                        cacheReadTokens=0,thinkingTokens=0)))
        continue
    method, ident = msg.get("method"), msg.get("id")
    mode = os.environ.get("SYNTHETIC_MODE", "")
    if mode == "auth":
        send(dict(type="response", id=ident, error=dict(code=-32001, message="private diagnostic")))
    elif method == "droid.list_models":
        send(dict(type="response", id=ident, result=dict(models=[
            dict(id="factory/example", displayName="Example",
                 supportedReasoningEfforts=["low", "medium", "high", "dynamic"],
                 disabledReasoningEfforts=["high"], defaultReasoningEffort="medium"),
            dict(id="factory/disabled", displayName="Disabled", disabled=True),
            dict(id="factory/example", displayName="Duplicate"),
            dict(id="/private/path", displayName="Private"),
            dict(id="bad", supportedReasoningEfforts="high"),
            dict(id="factory/plain", displayName="Plain", supportedReasoningEfforts=[]),
        ])))
    elif method == "droid.initialize_session":
        send(dict(type="response", id=ident, result=dict(sessionId="synthetic-session")))
    elif method == "droid.load_session":
        send(dict(type="response", id=ident,
                  result=dict(session=dict(cwd=os.getcwd()), cwd=os.getcwd() if mode != "mismatch" else "/")))
        if mode == "mismatch":
            # The adapter must not submit after a mismatched resume.
            pass
    elif method == "droid.update_session_settings":
        send(dict(type="response", id=ident, result={}))
    elif method == "droid.add_user_message":
        send(dict(type="response", id=ident, result={}))
        if mode == "turnauth":
            notice(dict(type="error", errorType="SessionError", message="private diagnostic"))
            notice(dict(type="agent_turn_completed", reason="model_authentication_failed",
                        tokenUsage=dict(inputTokens=0,outputTokens=0,cacheCreationTokens=0,
                                        cacheReadTokens=0,thinkingTokens=0)))
            continue
        notice(dict(type="tool_call", toolUse=dict(type="tool_use", id="tool-1",
                    name="execute", input={"command":"echo synthetic"})))
        send(dict(type="request", id="permission", method="droid.request_permission",
                  params=dict(confirmationType="exec", details=dict(type="exec",
                      fullCommand="echo synthetic", command="echo synthetic"),
                      toolUses=[dict(toolUse=dict(type="tool_use", id="tool-1",
                              name="execute", input={"command":"echo synthetic"}))])))
    else:
        send(dict(type="response", id=ident, error=dict(code=-32601, message="unsupported")))
"""


class DroidTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-droid-test-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.project = self.base / "project"
        self.state = self.base / "gateway"
        for path in (self.home, self.project, self.state):
            path.mkdir()
        self.command = self.base / "droid-peer"
        self.command.write_text("#!" + sys.executable + "\n" + PEER)
        self.command.chmod(0o700)
        self.log = self.base / "synthetic.jsonl"
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), AGW_HOME=str(self.state))
        )
        self.enterContext(patch.object(config, "HOME", self.state))
        self.enterContext(patch.object(engine, "HOME", self.state))
        self.enterContext(patch.object(config, "sandbox", return_value=()))

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def context(self, **kwargs):
        return Context(
            "droid",
            self.project,
            self.state,
            str(self.command),
            {
                "PATH": os.environ["PATH"],
                "HOME": str(self.home),
                "SYNTHETIC_LOG": str(self.log),
            },
            **kwargs,
        )

    async def test_catalog_without_session_and_auth_failure(self):
        backend = Droid(self.context())
        models = await asyncio.wait_for(backend.catalog(), 5)
        self.assertIsNone(backend.proc)
        self.assertEqual([m.id for m in models], ["factory/example", "factory/plain"])
        self.assertEqual(models[0].efforts, ("low", "medium"))
        self.assertEqual(models[0].default_effort, "medium")
        self.assertEqual(models[1].efforts, ())
        self.assertEqual(
            [(r["method"], r["params"]) for r in self.records()],
            [("droid.list_models", {"includeDisabled": False})],
        )
        ctx = self.context()
        ctx.env["SYNTHETIC_MODE"] = "auth"
        self.assertEqual(await asyncio.wait_for(Droid(ctx).catalog(), 5), ())

    async def test_effort_on_new_and_resumed_session(self):
        async def emit(event):
            pass

        async def approve(event):
            return False

        for sid in (None, "synthetic-session"):
            ctx = self.context(
                session_id=sid, model="factory/example", options={"_effort": "high"}
            )
            await asyncio.wait_for(Droid(ctx).run("synthetic", emit, approve), 5)
        records = self.records()
        for method in ("droid.initialize_session", "droid.update_session_settings"):
            params = next(r["params"] for r in records if r["method"] == method)
            self.assertEqual(params["autonomyLevel"], "off")
            self.assertEqual(params["reasoningEffort"], "high")
            self.assertEqual(params["modelId"], "factory/example")

    async def test_mobile_first_send_permission_and_resume(self):
        profile = config.Profile(
            "droid",
            "droid",
            "Synthetic Droid",
            str(self.command),
            self.project,
            ("test-model",),
            {},
        )
        original = config.Profile.context

        def context(p, *args, **kwargs):
            ctx = original(p, *args, **kwargs)
            ctx.env["SYNTHETIC_LOG"] = str(self.log)
            return ctx

        self.enterContext(patch.object(config.Profile, "context", context))
        host = engine.Host(
            SimpleNamespace(limit=4, approval=2, idle=60), profile, "test", {}, Droid
        )
        try:
            approvals = await asyncio.wait_for(conversation(self, host, self.home), 10)
            self.assertEqual(len(approvals), 2)
        finally:
            await host.close()
        records = self.records()
        methods = [r["method"] for r in records if r["method"]]
        self.assertEqual(methods.count("droid.initialize_session"), 1)
        self.assertEqual(methods.count("droid.load_session"), 1)
        self.assertEqual(methods.count("droid.update_session_settings"), 1)
        self.assertEqual(methods.count("droid.add_user_message"), 2)
        self.assertEqual(
            [
                r["result"]["selectedOption"]
                for r in records
                if r["result"] and "selectedOption" in r["result"]
            ],
            ["cancel", "cancel"],
        )
        for r in records:
            self.assertNotIn("--skip-permissions-unsafe", r["argv"])
            self.assertNotIn("--auto", r["argv"])
            self.assertIn("stream-jsonrpc", r["argv"])
        init = next(
            r["params"] for r in records if r["method"] == "droid.initialize_session"
        )
        self.assertEqual(init["autonomyLevel"], "off")

    async def test_auth_failure_and_resume_directory_mismatch(self):
        for mode, sid, error in (
            ("auth", None, LoginRequired),
            ("mismatch", "synthetic-session", RuntimeError),
            ("turnauth", None, LoginRequired),
        ):
            ctx = Context(
                "droid",
                self.project,
                self.state,
                str(self.command),
                {
                    "PATH": os.environ["PATH"],
                    "HOME": str(self.home),
                    "SYNTHETIC_LOG": str(self.log),
                    "SYNTHETIC_MODE": mode,
                },
                session_id=sid,
            )
            backend = Droid(ctx)

            async def emit(event):
                if mode != "turnauth" or event.get("type") != "session":
                    self.fail("Unexpected session or output")

            async def approve(event):
                self.fail("No approval expected")

            with self.subTest(mode=mode), self.assertRaises(error):
                await asyncio.wait_for(backend.run("synthetic", emit, approve), 5)
            self.assertIsNone(backend.proc)
        self.assertEqual(
            [r["method"] for r in self.records()].count("droid.add_user_message"), 1
        )


PRIVATE_DROID = (
    Path(__file__).resolve().parents[1]
    / "sdk/node_modules/@factory/cli-darwin-arm64/bin/droid"
)


@unittest.skipUnless(
    sys.platform == "darwin"
    and Path("/usr/bin/sandbox-exec").is_file()
    and PRIVATE_DROID.is_file(),
    "macOS sandbox and private Droid CLI required",
)
class DroidLocalTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_catalog_without_session_or_credentials(self):
        with tempfile.TemporaryDirectory(prefix="agw-droid-catalog-") as tmp:
            root = Path(tmp).resolve()
            binary = PRIVATE_DROID.resolve()
            policy = (
                "(version 1)(allow default)(deny network*)"
                '(deny file-read-data file-map-executable (subpath "/Users"))'
                "(allow file-read-data file-map-executable (literal "
                + json.dumps(str(binary))
                + "))"
            )
            ctx = Context(
                "droid",
                root,
                root,
                str(binary),
                {"HOME": str(root), "TMPDIR": str(root), "PATH": os.defpath},
                prefix=("/usr/bin/sandbox-exec", "-p", policy),
            )
            methods = []

            class ObservedDroid(Droid):
                async def call(self, method, params):
                    methods.append(method)
                    return await super().call(method, params)

            backend = ObservedDroid(ctx)
            models = await asyncio.wait_for(backend.catalog(), 20)
            self.assertEqual(methods, ["droid.list_models"])
            self.assertTrue(models)
            self.assertIsNone(backend.proc)
            self.assertTrue(all(m.id == m.native for m in models))

    async def test_native_custom_model_mobile_and_resume(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-droid-local-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        home, project, state = (base / p for p in ("home", "project", "gateway"))
        for path in (home, project, state):
            path.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), AGW_HOME=str(state)))
        self.enterContext(patch.object(config, "HOME", state))
        self.enterContext(patch.object(engine, "HOME", state))
        calls = []

        async def model(request):
            if request.method != "POST" or not request.path.endswith(
                "/chat/completions"
            ):
                return web.Response(status=404)
            body = await request.json()
            calls.append(sum(m.get("role") == "user" for m in body.get("messages", [])))
            common = {
                "id": "synthetic",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "synthetic-model",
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
        settings = state / "workers/droid/.factory/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "customModels": [
                        {
                            "id": "custom:synthetic",
                            "model": "synthetic-model",
                            "displayName": "Synthetic",
                            "baseUrl": f"http://127.0.0.1:{port}/v1",
                            "apiKey": "${SYNTHETIC_API_KEY}",
                            "provider": "generic-chat-completion-api",
                            "maxOutputTokens": 256,
                        }
                    ]
                }
            )
        )
        original = config.Profile.context

        def context(profile, *args, **kwargs):
            ctx = original(profile, *args, **kwargs)
            for key in list(ctx.env):
                if "proxy" in key.lower():
                    ctx.env.pop(key)
            ctx.env.update(
                SYNTHETIC_API_KEY="synthetic-local", NO_PROXY="127.0.0.1,localhost"
            )
            ctx.prefix = (
                *ctx.prefix[:2],
                ctx.prefix[2]
                + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))',
            )
            return ctx

        self.enterContext(patch.object(config.Profile, "context", context))
        profile = config.Profile(
            "droid",
            "droid",
            "Synthetic",
            str(PRIVATE_DROID),
            project,
            ("custom:synthetic",),
            {},
        )
        host = engine.Host(
            SimpleNamespace(limit=4, approval=2, idle=60), profile, "test", {}, Droid
        )
        try:
            await asyncio.wait_for(conversation(self, host, home), 40)
            self.assertGreaterEqual(len(calls), 2)
            self.assertGreaterEqual(calls[-1], 2)
        finally:
            await host.close()
