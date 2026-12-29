"""Vendor-shaped local subprocess tests for native CLI adapters."""

import asyncio
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw.backend import Context, LoginRequired
from agw import config, native_stream


# Independent expected class/command map. Protocol records below follow each
# CLI's documented JSON or text output; no shared fake-worker replaces them.
EXPECTED = {
    "zcode": (native_stream.ZCode, "zcode"),
    "minimax": (native_stream.MiniMax, "mcode"),
    "junie": (native_stream.Junie, "junie"),
    "goose": (native_stream.Goose, "goose"),
    "vibe": (native_stream.Vibe, "vibe"),
    "kiro": (native_stream.Kiro, "kiro-cli"),
    "devin": (native_stream.Devin, "devin"),
}
EXPECTED_CAPABILITIES = {
    "zcode": frozenset({"resume"}),
    "minimax": frozenset({"resume"}),
    "junie": frozenset({"resume"}),
    "goose": frozenset({"resume"}),
    "vibe": frozenset({"resume"}),
    "kiro": frozenset({"resume"}),
    "devin": frozenset({"resume"}),
}
GOOSE_HANDLE = "goose-thread-0123456789abcdef0123456789abcdef"


class NativeStreamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="agw-native-stream-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.log = self.root / "received.json"
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.root),
            "NATIVE_FIXTURE_LOG": str(self.log),
            "NATIVE_FIXTURE_OUTPUT": "",
            "NATIVE_FIXTURE_EXIT": "0",
            "NATIVE_FIXTURE_SESSION": "native-session",
        }
        self.events = []

    def script(self):
        path = self.root / "native-cli"
        path.write_text(
            "#!" + sys.executable + "\n"
            + "import json, os, sys\n"
            + "argv=sys.argv[1:]\n"
            + "body=sys.stdin.read()\n"
            + "open(os.environ['NATIVE_FIXTURE_LOG'],'w').write(json.dumps({'argv':argv,'stdin':body}))\n"
            + "if '--export' in argv: open(argv[argv.index('--export')+1],'w').write(json.dumps({'session_id':os.environ['NATIVE_FIXTURE_SESSION']}))\n"
            + "if '--output-dir' in argv:\n os.makedirs(argv[argv.index('--output-dir')+1],exist_ok=True); open(os.path.join(argv[argv.index('--output-dir')+1],'export.json'),'w').write(json.dumps({'session_id':os.environ['NATIVE_FIXTURE_SESSION'],'outcome':'finished'}))\n"
            + "sys.stdout.write(os.environ['NATIVE_FIXTURE_OUTPUT']); sys.stdout.flush()\n"
            + "sys.stderr.write(os.environ.get('NATIVE_FIXTURE_STDERR',''))\n"
            + "sys.stderr.write('x' * int(os.environ.get('NATIVE_FIXTURE_PADDING','0'))); sys.stderr.flush()\n"
            + "sys.exit(int(os.environ['NATIVE_FIXTURE_EXIT']))\n"
        )
        path.chmod(0o700)
        return str(path)

    def context(self, kind, command, session_id=None, model=""):
        return Context(
            kind, self.root, self.root, command, dict(self.env),
            model=model, session_id=session_id,
        )

    async def emit(self, event):
        self.events.append(event)

    async def deny(self, _request):
        self.fail("a one-shot CLI without a decision channel requested approval")

    def vendor_output(self, kind, session="native-session"):
        lines = {
            "minimax": [
                {"schemaVersion": 1, "sequence": 1, "type": "session.started", "sessionId": session},
                {"schemaVersion": 1, "sequence": 2, "type": "item.updated", "sessionId": session,
                 "contentDelta": "MINIMAX_PRIVATE_REASONING", "item": {"id": "reason-1", "type": "reasoning"}},
                {"schemaVersion": 1, "sequence": 3, "type": "item.updated", "sessionId": session,
                 "contentDelta": "MINIMAX_PRIVATE_TOOL_INPUT", "item": {"id": "tool-1", "type": "tool_call"}},
                {"schemaVersion": 1, "sequence": 4, "type": "item.updated", "sessionId": session,
                 "contentDelta": "Mini", "item": {"id": "msg-1", "type": "agent_message"}},
                {"schemaVersion": 1, "sequence": 5, "type": "item.updated", "sessionId": session,
                 "item": {"id": "msg-1", "type": "agent_message", "text": "MiniMax"}},
                {"schemaVersion": 1, "sequence": 6, "type": "item.updated", "sessionId": session,
                 "item": {"id": "msg-1", "type": "agent_message", "text": "MiniMax reply"}},
                {"schemaVersion": 1, "sequence": 7, "type": "item.updated", "sessionId": session,
                 "item": {"id": "msg-1", "type": "agent_message", "text": "MiniMax reply"}},
                {"schemaVersion": 1, "sequence": 8, "type": "item.started", "sessionId": session,
                 "item": {"id": "tool-1", "type": "tool_call", "name": "read", "input": {"path": "fixture"}}},
                {"schemaVersion": 1, "sequence": 9, "type": "item.completed", "sessionId": session,
                 "item": {"id": "tool-1", "type": "tool_call", "status": "success", "output": "fixture bytes"}},
                {"schemaVersion": 1, "sequence": 10, "type": "turn.completed", "sessionId": session,
                 "result": {"status": "succeeded"}},
                {"schemaVersion": 1, "sequence": 11, "type": "exec.completed", "sessionId": session,
                 "result": {"status": "succeeded"}},
            ],
            "junie": [
                {"type": "session", "sessionId": session},
                {"type": "step", "text": "Junie reply"},
                {"type": "result", "result": "Junie reply", "errors": []},
            ],
            "goose": [
                {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "USER_PRIVATE_TEXT"}]}},
                {"type": "message", "message": {"role": "assistant", "content": [
                    {"type": "thinking", "text": "GOOSE_PRIVATE_REASONING"},
                    {"type": "text", "text": "Goose reply"},
                ]}},
                {"type": "complete", "status": "success", "session_id": session},
            ],
            "vibe": [
                {"type": "system", "subtype": "init"},
                {"role": "assistant", "content": "Vibe reply"},
            ],
            "kiro": [
                {"type": "assistantResponse", "data": {"sessionId": session, "content": "Kiro reply"}},
                {"type": "runComplete", "data": {"sessionId": session}},
            ],
        }
        if kind == "zcode":
            return json.dumps({"sessionId": session, "response": "ZCode reply"})
        if kind == "devin":
            return "Devin reply\n"
        return "\n".join(json.dumps(record) for record in lines[kind]) + "\n"

    def test_fixed_registry_and_capability_boundary(self):
        self.assertEqual(set(EXPECTED), {"zcode", "minimax", "junie", "goose", "vibe", "kiro", "devin"})
        for kind, (backend_type, executable) in EXPECTED.items():
            with self.subTest(kind=kind):
                backend = backend_type(self.context(kind, executable))
                self.assertEqual(backend.ctx.command, executable)
                self.assertEqual(backend.capabilities, EXPECTED_CAPABILITIES[kind])
                self.assertNotIn("approve", backend.capabilities)
                self.assertNotIn("steer", backend.capabilities)

    def test_zcode_app_bundle_is_copied_to_private_thread_state(self):
        resources = self.root / "ZCode.app" / "Contents" / "Resources"
        cli = resources / "glm" / "zcode.cjs"
        cli.parent.mkdir(parents=True)
        cli.write_text("// fixture entry\n")
        bundled_source = resources / "config" / "provider" / "zcode-builtin.json"
        bundled_source.parent.mkdir(parents=True)
        bundled_source.write_text('{"schemaVersion":1,"revision":7}\n')
        state = self.root / "thread"
        state.mkdir(mode=0o700)
        backend = native_stream.ZCode(Context(
            "zcode", self.root, state, str(cli), dict(self.env),
        ))
        env = backend.environment()
        active = Path(env["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"])
        bundled = Path(env["ZCODE_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE"])
        self.assertTrue(active.is_relative_to(state.resolve()))
        self.assertTrue(bundled.is_relative_to(state.resolve()))
        self.assertEqual(active.read_text(), bundled_source.read_text())
        self.assertEqual(bundled.read_text(), bundled_source.read_text())
        self.assertEqual(active.stat().st_mode & 0o777, 0o600)
        self.assertEqual(bundled.stat().st_mode & 0o777, 0o600)
        self.assertEqual(bundled_source.read_text(), '{"schemaVersion":1,"revision":7}\n')
        argv = backend.arguments("fixture prompt")
        alias = Path(argv[argv.index("--cwd") + 1])
        self.assertTrue(alias.is_symlink())
        self.assertTrue(alias.is_relative_to(state.resolve()))
        self.assertEqual(alias.resolve(strict=True), self.root.resolve())

    async def test_vendor_protocol_and_child_receives_prompt(self):
        for kind, (backend_type, _executable) in EXPECTED.items():
            with self.subTest(kind=kind):
                self.log.unlink(missing_ok=True)
                self.env["NATIVE_FIXTURE_OUTPUT"] = self.vendor_output(kind)
                command = self.script()
                backend = backend_type(self.context(kind, command))
                prompt = "read this unique test token: frobnitz"
                await asyncio.wait_for(backend.run(prompt, self.emit, self.deny), 5)
                received = json.loads(self.log.read_text())
                if kind == "minimax":
                    self.assertEqual(json.loads(received["stdin"]), {"prompt": prompt})
                    self.assertEqual(received["argv"][0], "exec")
                    self.assertIn("stream-json", received["argv"])
                elif kind == "zcode":
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("plan", received["argv"])
                    self.assertIn("--json", received["argv"])
                elif kind == "junie":
                    self.assertIn(f"--task", received["argv"])
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("--config-default-locations=false", received["argv"])
                    self.assertIn("--model-default-locations=false", received["argv"])
                    self.assertFalse(any("default-locations" in arg and not arg.startswith((
                        "--config-default-locations=", "--model-default-locations=",
                    )) for arg in received["argv"]))
                    self.assertIn("json-stream", received["argv"])
                elif kind == "goose":
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("stream-json", received["argv"])
                    self.assertIn("--no-profile", received["argv"])
                    self.assertIn("--quiet", received["argv"])
                    self.assertIn("--name", received["argv"])
                    self.assertNotIn("--session-id", received["argv"])
                    self.assertNotIn("--resume", received["argv"])
                    handle = next(event["id"] for event in self.events if event.get("type") == "session")
                    self.assertEqual(received["argv"][received["argv"].index("--name") + 1], handle)
                elif kind == "vibe":
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("streaming", received["argv"])
                    self.assertIn("--output-dir", received["argv"])
                    self.assertNotIn("--session-id", received["argv"])
                    self.assertNotIn("--resume", received["argv"])
                elif kind == "kiro":
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("stream-json", received["argv"])
                    self.assertIn("--no-interactive", received["argv"])
                elif kind == "devin":
                    self.assertIn(prompt, received["argv"])
                    self.assertIn("--print", received["argv"])
                    self.assertIn("normal", received["argv"])
                    self.assertIn("--export", received["argv"])
                self.assertTrue(any(event.get("type") == "text" and "reply" in event.get("delta", "") for event in self.events))
                if kind == "minimax":
                    self.assertEqual(
                        "".join(event["delta"] for event in self.events if event.get("type") == "text"),
                        "MiniMax reply",
                    )
                    self.assertTrue(any(event.get("type") == "tool_start" for event in self.events))
                    self.assertTrue(any(event.get("type") == "tool_end" and event.get("ok") for event in self.events))
                    visible = "".join(event.get("delta", "") for event in self.events if event.get("type") == "text")
                    self.assertEqual(visible, "MiniMax reply")
                    self.assertNotIn("PRIVATE", visible)
                if kind == "goose":
                    visible = "".join(event.get("delta", "") for event in self.events if event.get("type") == "text")
                    self.assertEqual(visible, "Goose reply")
                    self.assertNotIn("PRIVATE", visible)
                if kind != "devin":
                    self.assertTrue(any(event.get("type") == "session" for event in self.events))
                self.assertIsNone(backend.proc)
                self.events.clear()

    async def test_resume_uses_only_native_id_or_native_name(self):
        for kind, (backend_type, _executable) in EXPECTED.items():
            with self.subTest(kind=kind):
                self.env["NATIVE_FIXTURE_OUTPUT"] = self.vendor_output(kind, "native-session")
                command = self.script()
                native_handle = GOOSE_HANDLE if kind == "goose" else "native-session"
                backend = backend_type(self.context(kind, command, native_handle))
                await asyncio.wait_for(backend.run("continue", self.emit, self.deny), 5)
                received = json.loads(self.log.read_text())
                argv = received["argv"]
                if kind in {"zcode", "minimax", "junie", "kiro"}:
                    self.assertIn("native-session", argv)
                elif kind == "goose":
                    self.assertIn(GOOSE_HANDLE, argv)
                    self.assertIn("--resume", argv)
                    self.assertIn("--name", argv)
                elif kind == "vibe":
                    self.assertIn("native-session", argv)
                    self.assertIn("--resume", argv)
                    self.assertNotIn("--session-id", argv)
                else:
                    self.assertIn("native-session", argv)
                    self.assertIn("--resume", argv)

    async def test_failure_auth_error_truncated_and_invalid_session_fail_closed(self):
        failures = {
            "zcode": ['{"sessionId":"s","response":"partial"'],
            "minimax": ['{"schemaVersion":1,"type":"exec.completed","result":{"status":"failed"}}'],
            "junie": ['{"type":"session","sessionId":"../escape"}', '{"type":"result","result":"reply","errors":[]}'],
            "goose": ['{"type":"error","message":"authentication failed"}', '{"type":"complete","status":"success"}'],
            "vibe": ['{"type":"result","is_error":true,"error":"authentication failed"}'],
            "kiro": ['{"type":"runError","data":{"sessionId":"s","message":"authentication failed"}}'],
            "devin": [],
        }
        for kind, (backend_type, _executable) in EXPECTED.items():
            with self.subTest(kind=kind):
                self.env["NATIVE_FIXTURE_OUTPUT"] = "\n".join(failures[kind]) + ("\n" if failures[kind] else "")
                self.env["NATIVE_FIXTURE_EXIT"] = "0"
                backend = backend_type(self.context(kind, self.script()))
                with self.assertRaises(RuntimeError):
                    await asyncio.wait_for(backend.run("prompt", self.emit, self.deny), 5)
                self.assertIsNone(backend.proc)
        self.env["NATIVE_FIXTURE_OUTPUT"] = "ordinary response"
        self.env["NATIVE_FIXTURE_EXIT"] = "7"
        backend = native_stream.Devin(self.context("devin", self.script()))
        self.events.clear()
        with self.assertRaises(RuntimeError):
            await backend.run("prompt", self.emit, self.deny)
        self.assertIsNone(backend.proc)
        self.assertFalse(self.events)

        for kind, (backend_type, _executable) in EXPECTED.items():
            with self.subTest(kind=kind, malicious_resume=True):
                backend = backend_type(self.context(kind, self.script(), "../outside"))
                with self.assertRaises(RuntimeError):
                    await backend.run("prompt", self.emit, self.deny)
                self.assertIsNone(backend.proc)

        self.env["NATIVE_FIXTURE_EXIT"] = "0"
        self.env["NATIVE_FIXTURE_OUTPUT"] = "safe-looking response"
        self.env["NATIVE_FIXTURE_SESSION"] = "../outside"
        backend = native_stream.Devin(self.context("devin", self.script()))
        self.events.clear()
        with self.assertRaises(RuntimeError):
            await backend.run("prompt", self.emit, self.deny)
        self.assertFalse(self.events)

    async def test_minimax_explicit_login_error_is_safe_and_unknown_errors_stay_generic(self):
        command = self.script()
        self.env["NATIVE_FIXTURE_OUTPUT"] = ""
        self.env["NATIVE_FIXTURE_EXIT"] = "1"
        self.env["NATIVE_FIXTURE_STDERR"] = (
            "Sign in to MiniMax to use Agent features. Run `mcode login`, then retry. "
            "api_key=sk-test-secret https://login.example.invalid/private?token=secret\n"
        )
        # Keep stderr large without exceeding Linux's per-variable exec limit.
        self.env["NATIVE_FIXTURE_PADDING"] = str(128 * 1024)
        backend = native_stream.MiniMax(self.context("minimax", command))
        with self.assertRaises(LoginRequired) as caught:
            await backend.run("prompt", self.emit, self.deny)
        self.assertEqual(str(caught.exception), "Login required")
        self.assertNotIn("sk-test-secret", str(caught.exception))
        self.assertNotIn("login.example.invalid", str(caught.exception))
        self.assertIsNone(backend.proc)

        del self.env["NATIVE_FIXTURE_PADDING"]
        self.env["NATIVE_FIXTURE_STDERR"] = (
            ("x" * (native_stream.LOGIN_SCAN_LIMIT + 1))
            + "Sign in to MiniMax to use Agent features.\n"
        )
        backend = native_stream.MiniMax(self.context("minimax", command))
        with self.assertRaises(RuntimeError) as caught:
            await backend.run("prompt", self.emit, self.deny)
        self.assertEqual(str(caught.exception), "Native CLI exited unsuccessfully")
        self.assertIsNone(backend.proc)

        self.env["NATIVE_FIXTURE_STDERR"] = (
            "provider failed api_key=sk-test-secret https://login.example.invalid/private\n"
        )
        backend = native_stream.MiniMax(self.context("minimax", command))
        with self.assertRaises(RuntimeError) as caught:
            await backend.run("prompt", self.emit, self.deny)
        self.assertEqual(str(caught.exception), "Native CLI exited unsuccessfully")
        self.assertNotIn("sk-test-secret", str(caught.exception))
        self.assertNotIn("login.example.invalid", str(caught.exception))
        self.assertIsNone(backend.proc)

    async def test_cancel_reaps_child_and_empty_completion_is_not_success(self):
        sleeper = self.root / "sleep-cli"
        sleeper.write_text("#!" + sys.executable + "\nimport time\ntime.sleep(60)\n")
        sleeper.chmod(0o700)
        for kind, (backend_type, _executable) in EXPECTED.items():
            with self.subTest(kind=kind):
                backend = backend_type(self.context(kind, str(sleeper)))
                task = asyncio.create_task(backend.run("prompt", self.emit, self.deny))
                await asyncio.sleep(0.1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 4)
                self.assertIsNone(backend.proc)
        self.env["NATIVE_FIXTURE_OUTPUT"] = ""
        backend = native_stream.ZCode(self.context("zcode", self.script()))
        with self.assertRaises(RuntimeError):
            await backend.run("prompt", self.emit, self.deny)

    async def test_zcode_profile_sandbox_loopback_resume(self):
        """Optional real app-bundle CLI; it never contacts a commercial model."""
        command = os.environ.get("AGW_ZCODE_CLI") or config.resolve_command("zcode", {})
        if not command or not Path(command).is_file():
            self.skipTest("trusted ZCode app bundle is not installed")
        try:
            from aiohttp import web
        except ImportError:
            self.skipTest("aiohttp unavailable")
        calls = []

        async def chat(request):
            calls.append(await request.json())
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            chunks = (
                {"id": "loopback", "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
                {"id": "loopback", "choices": [{"index": 0, "delta": {"content": "AGW local fake model reply"}, "finish_reason": None}]},
                {"id": "loopback", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            )
            for chunk in chunks:
                await response.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        port = server._server.sockets[0].getsockname()[1]

        async def reject_proxy(reader, writer):
            with contextlib.suppress(Exception):
                await reader.read(4096)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

        proxy = await asyncio.start_server(reject_proxy, "127.0.0.1", 0)
        proxy_port = proxy.sockets[0].getsockname()[1]
        try:
            # Keep the workspace outside the developer home ancestry. ZCode
            # loads dotenv files relative to cwd; using a build directory
            # beneath /Users would make it inspect an unrelated parent .env.
            isolated = tempfile.TemporaryDirectory(prefix="agw-zcode-sandbox-", dir="/tmp")
            self.addCleanup(isolated.cleanup)
            root = Path(isolated.name).resolve()
            home = root / "gateway-home"
            home.mkdir(mode=0o700)
            dotenv_parent = root / "dotenv-parent"
            dotenv_parent.mkdir()
            (dotenv_parent / ".env").write_text("AGW_PRIVATE_DOTENV_SENTINEL=must-not-be-read\n")
            blocked_work = dotenv_parent / "workspace"
            blocked_work.mkdir()
            blocked_state = root / "blocked-thread-state"
            blocked_state.mkdir(mode=0o700)
            network = {
                "HTTP_PROXY": f"http://127.0.0.1:{proxy_port}",
                "HTTPS_PROXY": f"http://127.0.0.1:{proxy_port}",
            }
            blocked_profile = config.Profile(
                "zcode", "zcode", "ZCode fixture", command, blocked_work, ("",),
                {"_network": network}, discover_models=False,
            )
            with patch.object(config, "HOME", home):
                blocked_ctx = blocked_profile.context({"cwd": str(blocked_work), "model": ""}, blocked_state, None)
            personal = Path(blocked_ctx.env["HOME"]) / ".zcode" / "v2" / "provider_config.json"
            personal.parent.mkdir(parents=True, exist_ok=True)
            personal.write_text(json.dumps({
                "schemaVersion": 1,
                "config": {
                    "providerConfigRules": {"providerRules": [{
                        "providerId": "loopback", "providerName": "Local Loopback",
                        "config": {
                            "group": "standard-personal",
                            "access": {"type": "api-key", "apiKey": "local-only"},
                            "api": {"type": "openai-chat-completions", "baseUrl": f"http://127.0.0.1:{port}/v1"},
                            "personalModelIds": ["fixture-model"],
                        },
                    }]},
                    "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
                    "defaultModelSelection": {"providerId": "loopback", "modelId": "fixture-model"},
                },
            }))
            personal.chmod(0o600)
            for env in (blocked_ctx.env,):
                env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] = str(personal)
                env["ZCODE_DATA_BASE_DIR"] = env["HOME"]
                env["ZCODE_HTTP_PROXY"] = f"http://127.0.0.1:{proxy_port}"
                env["ZCODE_NO_PROXY"] = "127.0.0.1,localhost"
            blocked_backend = native_stream.ZCode(blocked_ctx)
            blocked_events = []

            async def emit_blocked(event):
                blocked_events.append(event)

            await asyncio.wait_for(
                blocked_backend.run("must not load ancestor dotenv", emit_blocked, self.deny), 60
            )
            self.assertEqual(len(calls), 1)
            self.assertTrue(any(event.get("type") == "text" for event in blocked_events))
            self.assertFalse(any("AGW_PRIVATE_DOTENV_SENTINEL" in str(event) for event in blocked_events))

            session = next(event["id"] for event in blocked_events if event.get("type") == "session")
            self.assertTrue(any("AGW local fake model reply" in event.get("delta", "") for event in blocked_events))
            blocked_ctx.session_id = session
            blocked_events.clear()
            await asyncio.wait_for(
                blocked_backend.run("Continue with another short confirmation.", emit_blocked, self.deny), 60
            )
            self.assertTrue(any(event.get("type") == "session" and event.get("id") == session for event in blocked_events))
            self.assertTrue(any("AGW local fake model reply" in event.get("delta", "") for event in blocked_events))
            zcode_env = blocked_backend.environment()
            active = Path(zcode_env["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"])
            bundled = Path(zcode_env["ZCODE_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE"])
            self.assertTrue(active.is_relative_to(blocked_state))
            self.assertTrue(bundled.is_relative_to(blocked_state))
            self.assertTrue(active.exists() and bundled.exists())
            self.assertTrue(blocked_ctx.prefix and blocked_ctx.prefix[0] == "/usr/bin/sandbox-exec")
            self.assertEqual(len(calls), 2)
        finally:
            await runner.cleanup()
            proxy.close()
            await proxy.wait_closed()

    async def test_vibe_profile_local_provider_loopback_resume(self):
        """Exercise installed Vibe 3.x with only a private local model endpoint."""
        command = config.resolve_command("vibe", {})
        if not command or not Path(command).is_file():
            self.skipTest("trusted Vibe CLI is not installed")
        try:
            from aiohttp import web
        except ImportError:
            self.skipTest("aiohttp unavailable")
        calls = []

        async def chat(request):
            calls.append(await request.json())
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream; charset=utf-8"})
            await response.prepare(request)
            chunks = (
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {"content": "Vibe local fake reply"}, "finish_reason": None}]},
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}},
            )
            for chunk in chunks:
                await response.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        port = server._server.sockets[0].getsockname()[1]

        async def reject_proxy(reader, writer):
            with contextlib.suppress(Exception):
                await reader.read(4096)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

        proxy = await asyncio.start_server(reject_proxy, "127.0.0.1", 0)
        proxy_port = proxy.sockets[0].getsockname()[1]
        try:
            isolated = tempfile.TemporaryDirectory(prefix="agw-vibe-loopback-", dir="/tmp")
            self.addCleanup(isolated.cleanup)
            root = Path(isolated.name).resolve()
            home = root / "gateway-home"
            home.mkdir(mode=0o700)
            work = root / "workspace"
            work.mkdir()
            state = root / "thread-state"
            state.mkdir(mode=0o700)
            network = {
                "HTTP_PROXY": f"http://127.0.0.1:{proxy_port}",
                "HTTPS_PROXY": f"http://127.0.0.1:{proxy_port}",
            }
            profile = config.Profile(
                "vibe", "vibe", "Vibe fixture", command, work, ("",),
                {"_network": network}, discover_models=False,
            )
            provider_dir = home / "providers"
            provider_dir.mkdir(mode=0o700)
            provider_file = provider_dir / "vibe.json"
            provider_file.write_text(json.dumps({"OPENAI_API_KEY": "local-only"}))
            provider_file.chmod(0o600)
            with patch.object(config, "HOME", home):
                ctx = profile.context({"cwd": str(work), "model": ""}, state, None)
            user_home = Path(ctx.env["HOME"])
            config_path = user_home / ".vibe" / "config.toml"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                "active_model = \"fixture\"\n"
                "[[providers]]\nname = \"local\"\n"
                f"api_base = \"http://127.0.0.1:{port}/v1\"\n"
                "api_key_env_var = \"OPENAI_API_KEY\"\n"
                "api_style = \"openai\"\nbackend = \"generic\"\n"
                "[[models]]\nname = \"fixture-model\"\n"
                "alias = \"fixture\"\nprovider = \"local\"\n"
            )
            ctx.env["NO_PROXY"] = "127.0.0.1,localhost"
            ctx.env["no_proxy"] = "127.0.0.1,localhost"
            backend = native_stream.Vibe(ctx)
            events = []

            async def emit(event):
                events.append(event)

            async def deny(_request):
                return False

            await asyncio.wait_for(backend.run("Reply with a short confirmation.", emit, deny), 45)
            session = next(event["id"] for event in events if event.get("type") == "session")
            self.assertTrue(any("Vibe local fake reply" in event.get("delta", "") for event in events))
            self.assertEqual(list((state / "native-stream" / "vibe").glob("turn-*")), [])
            ctx.session_id = session
            events.clear()
            await asyncio.wait_for(backend.run("Continue with a short confirmation.", emit, deny), 45)
            self.assertTrue(any(event.get("type") == "session" and event.get("id") == session for event in events))
            self.assertTrue(any("Vibe local fake reply" in event.get("delta", "") for event in events))
            self.assertEqual(len(calls), 2)
            self.assertEqual(list((state / "native-stream" / "vibe").glob("turn-*")), [])
        finally:
            await runner.cleanup()
            proxy.close()
            await proxy.wait_closed()

    async def test_minimax_profile_local_provider_loopback_resume(self):
        """Exercise installed MCode with a private custom provider on loopback."""
        command = config.resolve_command("minimax", {})
        if not command or not Path(command).is_file():
            self.skipTest("trusted MiniMax Code CLI is not installed")
        try:
            from aiohttp import web
        except ImportError:
            self.skipTest("aiohttp unavailable")
        calls = []

        async def chat(request):
            calls.append(await request.json())
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream; charset=utf-8"})
            await response.prepare(request)
            records = (
                {"schemaVersion": 1, "type": "session.started", "sessionId": "loopback-session"},
                {"schemaVersion": 1, "type": "item.updated", "sessionId": "loopback-session",
                 "contentDelta": "MiniMax local fake reply", "item": {"id": "answer", "type": "agent_message"}},
                {"schemaVersion": 1, "type": "item.completed", "sessionId": "loopback-session",
                 "item": {"id": "answer", "type": "agent_message", "text": "MiniMax local fake reply"}},
                {"schemaVersion": 1, "type": "turn.completed", "sessionId": "loopback-session",
                 "result": {"status": "succeeded"}},
                {"schemaVersion": 1, "type": "exec.completed", "sessionId": "loopback-session",
                 "result": {"status": "succeeded"}},
            )
            for record in records:
                await response.write(("data: " + json.dumps(record) + "\n\n").encode())
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        port = server._server.sockets[0].getsockname()[1]
        try:
            isolated = tempfile.TemporaryDirectory(prefix="agw-minimax-loopback-", dir="/tmp")
            self.addCleanup(isolated.cleanup)
            root = Path(isolated.name).resolve()
            home = root / "gateway-home"
            home.mkdir(mode=0o700)
            work = root / "workspace"
            work.mkdir()
            state = root / "thread-state"
            state.mkdir(mode=0o700)
            providers = home / "providers"
            providers.mkdir(mode=0o700)
            key_file = providers / "minimax.json"
            key_file.write_text(json.dumps({"MCODE_PROVIDER_API_KEY": "local-only"}))
            key_file.chmod(0o600)
            profile = config.Profile(
                "minimax", "mcode", "MiniMax fixture", command, work,
                ("custom_provider:local-loopback/fixture-model",),
                {"_network": {
                    "HTTP_PROXY": "http://127.0.0.1:1",
                    "HTTPS_PROXY": "http://127.0.0.1:1",
                }}, discover_models=False,
            )
            with patch.object(config, "HOME", home):
                ctx = profile.context({
                    "cwd": str(work),
                    "model": "custom_provider:local-loopback/fixture-model",
                }, state, None)
            ctx.env.update({"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
            add = await asyncio.create_subprocess_exec(
                command, "provider", "add", "--name", "Local Loopback",
                "--base-url", f"http://127.0.0.1:{port}/v1",
                "--api-format", "openai-completions", "--model", "fixture-model",
                "--api-key-env", "MCODE_PROVIDER_API_KEY", "--context-limit", "32768",
                "--output-limit", "1024", cwd=str(work), env=ctx.env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(add.communicate(), 20)
            self.assertEqual(add.returncode, 0, stdout.decode("utf-8", "replace")[:300])
            listed = await asyncio.create_subprocess_exec(
                command, "provider", "list", "--json", cwd=str(work), env=ctx.env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            listed_out, _ = await listed.communicate()
            self.assertIn(b"local-loopback", listed_out)
            self.assertIn("MCODE_PROVIDER_API_KEY", ctx.env)
            backend = native_stream.MiniMax(ctx)
            original_launch = ctx.launch
            launched = []

            async def capture_launch(args, **kwargs):
                proc = await original_launch(args, **{**kwargs, "stderr": True})
                launched.append(proc)
                return proc

            ctx.launch = capture_launch
            events = []

            async def emit(event):
                events.append(event)

            first_prompt = "Remember the local marker: birch-752."
            second_prompt = "Repeat the marker from our earlier turn."
            try:
                await asyncio.wait_for(backend.run(first_prompt, emit, self.deny), 45)
            except RuntimeError as exc:
                if isinstance(exc, LoginRequired):
                    self.assertEqual(calls, [])
                    self.skipTest("installed MCode requires native MiniMax login before Agent calls; no credential was used")
                error = await launched[-1].stderr.read() if launched and launched[-1].stderr else b""
                safe_error = error.decode("utf-8", "replace")
                if "Sign in to MiniMax to use Agent features" in safe_error:
                    self.assertEqual(calls, [])
                    self.skipTest("installed MCode requires native MiniMax login before Agent calls; no credential was used")
                self.fail(f"MCode failed ({exc}); stderr={safe_error[:500]}; calls={len(calls)}; events={events!r}")
            session = next(event["id"] for event in events if event.get("type") == "session")
            self.assertEqual(session, "loopback-session")
            self.assertTrue(any("MiniMax local fake reply" in event.get("delta", "") for event in events))
            self.assertEqual(
                sum(len(event.get("delta", "")) for event in events if event.get("type") == "text"),
                len("MiniMax local fake reply"),
            )
            ctx.session_id = session
            events.clear()
            await asyncio.wait_for(backend.run(second_prompt, emit, self.deny), 45)
            self.assertTrue(any(event.get("type") == "session" and event.get("id") == session for event in events))
            self.assertTrue(any("MiniMax local fake reply" in event.get("delta", "") for event in events))
            self.assertEqual(len(calls), 2)
            messages = json.dumps([request.get("messages", []) for request in calls], ensure_ascii=False)
            self.assertIn(first_prompt, messages)
            self.assertIn("MiniMax local fake reply", messages)
            self.assertIn(second_prompt, messages)
        finally:
            await runner.cleanup()

    async def test_goose_profile_openai_loopback_resume_keeps_context(self):
        """Use Goose's native name handle with real local OpenAI-compatible turns."""
        command = config.resolve_command("goose", {})
        if not command or not Path(command).is_file():
            self.skipTest("trusted Goose CLI is not installed")
        try:
            from aiohttp import web
        except ImportError:
            self.skipTest("aiohttp unavailable")
        calls = []

        async def chat(request):
            calls.append(await request.json())
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream; charset=utf-8"})
            await response.prepare(request)
            chunks = (
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {"content": "Goose local fake reply"}, "finish_reason": None}]},
                {"id": "loopback", "object": "chat.completion.chunk", "created": 1,
                 "model": "fixture-model", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}},
            )
            for chunk in chunks:
                await response.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        port = server._server.sockets[0].getsockname()[1]

        async def reject_proxy(reader, writer):
            with contextlib.suppress(Exception):
                await reader.read(4096)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

        proxy = await asyncio.start_server(reject_proxy, "127.0.0.1", 0)
        proxy_port = proxy.sockets[0].getsockname()[1]
        try:
            isolated = tempfile.TemporaryDirectory(prefix="agw-goose-loopback-", dir="/tmp")
            self.addCleanup(isolated.cleanup)
            root = Path(isolated.name).resolve()
            home = root / "gateway-home"
            home.mkdir(mode=0o700)
            work = root / "workspace"
            work.mkdir()
            state = root / "thread-state"
            state.mkdir(mode=0o700)
            providers = home / "providers"
            providers.mkdir(mode=0o700)
            key_file = providers / "goose.json"
            key_file.write_text(json.dumps({"OPENAI_API_KEY": "local-only"}))
            key_file.chmod(0o600)
            network = {
                "HTTP_PROXY": f"http://127.0.0.1:{proxy_port}",
                "HTTPS_PROXY": f"http://127.0.0.1:{proxy_port}",
            }
            profile = config.Profile(
                "goose", "goose", "Goose fixture", command, work, ("fixture-model",),
                {"_network": network}, discover_models=False,
            )
            with patch.object(config, "HOME", home):
                ctx = profile.context({"cwd": str(work), "model": "fixture-model"}, state, None)
            ctx.env.update({
                "GOOSE_PROVIDER": "openai",
                "OPENAI_HOST": f"http://127.0.0.1:{port}",
                "OPENAI_BASE_PATH": "v1/chat/completions",
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            })
            launch_args = []
            original_launch = ctx.launch

            async def record_launch(args, **kwargs):
                launch_args.append(list(args))
                return await original_launch(args, **kwargs)

            ctx.launch = record_launch
            backend = native_stream.Goose(ctx)
            events = []

            async def emit(event):
                events.append(event)

            async def deny(_request):
                return False

            first_prompt = "Remember the local marker: cedar-451."
            second_prompt = "Repeat the marker from our earlier turn."
            await asyncio.wait_for(backend.run(first_prompt, emit, deny), 30)
            handle = next(event["id"] for event in events if event.get("type") == "session")
            self.assertTrue(handle.startswith("goose-thread-"))
            self.assertTrue(any("Goose local fake reply" in event.get("delta", "") for event in events))
            self.assertIn("--name", launch_args[0])
            self.assertEqual(launch_args[0][launch_args[0].index("--name") + 1], handle)
            self.assertNotIn("--resume", launch_args[0])
            ctx.session_id = handle
            events.clear()
            await asyncio.wait_for(backend.run(second_prompt, emit, deny), 30)
            self.assertTrue(any(event.get("type") == "session" and event.get("id") == handle for event in events))
            self.assertTrue(any("Goose local fake reply" in event.get("delta", "") for event in events))
            self.assertIn("--resume", launch_args[1])
            self.assertEqual(launch_args[1][launch_args[1].index("--name") + 1], handle)
            self.assertGreaterEqual(len(calls), 2)
            all_messages = json.dumps([request.get("messages", []) for request in calls], ensure_ascii=False)
            self.assertIn(first_prompt, all_messages)
            self.assertIn("Goose local fake reply", all_messages)
            self.assertIn(second_prompt, all_messages)
        finally:
            await runner.cleanup()
            proxy.close()
            await proxy.wait_closed()


if __name__ == "__main__":
    unittest.main()
