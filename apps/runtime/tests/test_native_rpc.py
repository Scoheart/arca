"""Protocol-level tests for owned Codex, DSH and Cline adapters.

The child programs below are independent local protocol peers. They never use a
provider, credentials, user configuration, or the network.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import textwrap
import unittest

from agw.backend import Context
from agw.native_rpc import Cline, Codex, DeepSeek, _JsonRpcProcess, _safe_attachment_files


FAKE_NATIVE = r'''#!PYTHON
import json, os, sys

mode = os.path.basename(sys.argv[0])
if mode.startswith("cline"):
    log = os.environ.get("FIXTURE_ARGS_LOG")
    if log:
        with open(log, "a") as f: f.write(json.dumps(sys.argv[1:]) + "\n")
    if os.environ.get("FIXTURE_CLINE_ERROR"):
        print(json.dumps({"type":"error","event":{"message":"hidden fixture error"}}), flush=True)
        sys.exit(1)
    sid = os.environ.get("FIXTURE_CLINE_SID", "cline-fixture")
    print(json.dumps({"type":"run_start","event":{"sessionId":"cline-fixture"}}), flush=True)
    if not os.environ.get("FIXTURE_CLINE_EMPTY"):
        print(json.dumps({"type":"agent_event","event":{"type":"content_start","contentType":"text","text":"cline delta"}}), flush=True)
    print(json.dumps({"type":"agent_event","event":{"type":"content_start","contentType":"tool","toolCallId":"cline-tool","toolName":"read_file","input":{"path":"README.md"}}}), flush=True)
    print(json.dumps({"type":"agent_event","event":{"type":"content_end","contentType":"tool","toolCallId":"cline-tool","output":"synthetic file"}}), flush=True)
    final = "" if os.environ.get("FIXTURE_CLINE_EMPTY") else "cline delta"
    print(json.dumps({"type":"run_result","sessionId":sid,"text":final}), flush=True)
    sys.exit(0)

def send(value):
    print(json.dumps(value, separators=(",", ":")), flush=True)

for raw in sys.stdin:
    try: msg = json.loads(raw)
    except Exception: continue
    method, ident, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc":"2.0","id":ident,"result":{"serverInfo":{"name":"fixture"}}})
    elif method == "thread/start":
        send({"jsonrpc":"2.0","id":ident,"result":{"thread":{"id":"codex-fixture"}}})
    elif method == "thread/resume":
        sid = "other-thread" if os.environ.get("FIXTURE_CODEX_RESUME_OTHER") else params.get("threadId")
        send({"jsonrpc":"2.0","id":ident,"result":{"thread":{"id":sid}}})
    elif method == "turn/start":
        send({"jsonrpc":"2.0","id":ident,"result":{"turn":{"id":"turn-fixture"}}})
        if os.environ.get("FIXTURE_CODEX_HANG"):
            continue
        if os.environ.get("FIXTURE_CODEX_CROSS_THREAD_DONE"):
            send({"jsonrpc":"2.0","method":"turn/completed","params":{"threadId":"other-thread","turn":{"id":"turn-fixture","status":"completed"}}})
        send({"jsonrpc":"2.0","method":"item/agentMessage/delta","params":{"threadId":"codex-fixture","turnId":"turn-fixture","delta":"codex delta"}})
        send({"jsonrpc":"2.0","method":"turn/completed","params":{"threadId":"codex-fixture","turn":{"id":"turn-fixture","status":"completed"}}})
    elif method == "turn/steer":
        send({"jsonrpc":"2.0","id":ident,"result":{}})
    elif method == "turn/interrupt":
        send({"jsonrpc":"2.0","id":ident,"result":{}})
        send({"jsonrpc":"2.0","method":"turn/completed","params":{"threadId":params.get("threadId"),"turn":{"id":params.get("turnId"),"status":"interrupted"}}})
    elif method == "session/resume":
        send({"jsonrpc":"2.0","id":ident,"result":{}})
    elif method == "session/query":
        sid = params.get("sessionId")
        if os.environ.get("FIXTURE_DSH_QUERY_ERROR"):
            send({"jsonrpc":"2.0","id":ident,"error":{"code":-32602,"message":"fixture failure"}})
            continue
        if os.environ.get("FIXTURE_DSH_HANG"):
            continue
        send({"jsonrpc":"2.0","method":"session.event","params":{"sessionId":sid,"event":{"type":"command/run","data":{"commandId":"cmd-1","name":"fixture"}}}})
        completed = {"jsonrpc":"2.0","method":"session.query.completed","params":{"sessionId":sid,"commandId":"cmd-1","finalResponse":"dsh final","finishReason":"completed"}}
        result = {"jsonrpc":"2.0","id":ident,"result":{"kind":"prompt","messageId":"msg-1"}}
        if os.environ.get("FIXTURE_DSH_COMPLETE_FIRST"):
            send(completed)
            send(result)
        else:
            send(result)
            send(completed)
    elif method == "shutdown":
        send({"jsonrpc":"2.0","id":ident,"result":{}})
        sys.exit(0)
    else:
        send({"jsonrpc":"2.0","id":ident,"error":{"code":-32601,"message":"not found"}})
'''


class NativeRpcContracts(unittest.TestCase):
    def test_native_backend_capabilities_are_conservative_and_explicit(self):
        self.assertEqual(Codex.capabilities, frozenset({"resume", "steer", "approve"}))
        self.assertEqual(DeepSeek.capabilities, frozenset({"resume", "approve"}))
        self.assertEqual(Cline.capabilities, frozenset())


class NativeRpcAdapters(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cwd = self.root / "workspace"
        self.cwd.mkdir()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.script = self.root / "codex-fixture"
        self.script.write_text(FAKE_NATIVE.replace("#!PYTHON", f"#!{os.sys.executable}"))
        self.script.chmod(0o700)
        self.cline_script = self.root / "cline-fixture"
        self.cline_script.write_text(FAKE_NATIVE.replace("#!PYTHON", f"#!{os.sys.executable}"))
        self.cline_script.chmod(0o700)
        self.hang_script = self.root / "hang-fixture"
        self.hang_script.write_text(f"#!{os.sys.executable}\nimport time\ntime.sleep(5)\n")
        self.hang_script.chmod(0o700)

    def tearDown(self):
        self.tmp.cleanup()

    def context(self, kind, command=None, *, sid=None, options=None, env=None):
        native_options = {}
        if kind == "codex":
            native_options.update(
                provider="fixture", api_base="http://127.0.0.1:9/v1"
            )
        native_options.update(options or {})
        return Context(
            kind,
            self.cwd,
            self.state,
            str(command or self.script),
            {"PATH": os.environ.get("PATH", "") , **(env or {})},
            model="fixture-model",
            session_id=sid,
            options=native_options,
            workspace_root=self.cwd,
        )

    async def collect(self, backend, prompt="test prompt"):
        events = []
        async def emit(event):
            events.append(event)

        await backend.run(prompt, emit, lambda _detail: asyncio.sleep(0, result=False))
        return events

    async def test_codex_start_stream_steer_and_resume_use_native_rpc(self):
        backend = Codex(self.context("codex"))
        events = await self.collect(backend)
        self.assertEqual(backend.ctx.session_id, "codex-fixture")
        self.assertIn({"type": "session", "id": "codex-fixture"}, events)
        self.assertIn({"type": "text", "delta": "codex delta"}, events)
        await backend.close()

        resumed = Codex(self.context("codex", sid="codex-fixture"))
        self.assertIn({"type": "session", "id": "codex-fixture"}, await self.collect(resumed, "follow up"))
        await resumed.close()

    async def test_codex_ignores_cross_thread_completion_and_checks_resume_id(self):
        backend = Codex(self.context("codex", env={"FIXTURE_CODEX_CROSS_THREAD_DONE": "1"}))
        events = await self.collect(backend)
        self.assertIn({"type": "text", "delta": "codex delta"}, events)
        await backend.close()

        mismatch = Codex(self.context("codex", sid="expected-thread", env={"FIXTURE_CODEX_RESUME_OTHER": "1"}))
        with self.assertRaisesRegex(RuntimeError, "different thread"):
            await self.collect(mismatch)
        await mismatch.close()

    async def test_deepseek_native_home_keeps_private_dsh_state(self):
        from agw.execution_environment import Environment
        native_home = str(self.root / "user")
        backend = DeepSeek(self.context("dsh", env={"HOME": native_home},
            options={"_execution_environment": Environment("native")}))
        self.addAsyncCleanup(backend.close)
        await backend._ensure()
        self.assertEqual(backend.rpc.env["HOME"], native_home)
        self.assertEqual(backend.rpc.env["DSH_HOME"], str(self.state.resolve() / "dsh"))

    async def test_deepseek_query_and_resume_use_sdk_jsonrpc(self):
        backend = DeepSeek(self.context("dsh", options={"provider": "fixture"}))
        events = await self.collect(backend)
        self.assertTrue(backend.ctx.session_id.startswith("agw-"))
        self.assertIn({"type": "session", "id": backend.ctx.session_id}, events)
        self.assertIn({"type": "text", "delta": "dsh final"}, events)
        self.assertTrue(any(event.get("type") == "tool_start" for event in events))
        home = self.state / "dsh"
        self.assertEqual(home.stat().st_mode & 0o077, 0)
        patch = (home / "agw-read-only.patch.yml").read_text()
        self.assertIn("tool-bash", patch)
        await backend.close()

        resumed = DeepSeek(self.context("dsh", sid=backend.ctx.session_id))
        resumed_events = await self.collect(resumed, "next")
        self.assertTrue(resumed.restored)
        self.assertIn({"type": "session", "id": backend.ctx.session_id}, resumed_events)
        await resumed.close()

    async def test_deepseek_query_error_is_not_hidden_by_notification_wait(self):
        backend = DeepSeek(self.context("dsh", env={"FIXTURE_DSH_QUERY_ERROR": "1"}))
        with self.assertRaisesRegex(RuntimeError, "request failed"):
            await self.collect(backend)
        await backend.close()

    async def test_deepseek_completion_before_query_receipt_is_retained(self):
        backend = DeepSeek(self.context("dsh", env={"FIXTURE_DSH_COMPLETE_FIRST": "1"}))
        events = await self.collect(backend)
        self.assertIn({"type": "text", "delta": "dsh final"}, events)
        await backend.close()

    async def test_deepseek_disconnect_cancels_waiting_query(self):
        backend = DeepSeek(self.context("dsh", env={"FIXTURE_DSH_HANG": "1"}, options={"_native_rpc_timeout": 10}))
        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(backend.run("cancel me", emit, lambda _detail: asyncio.sleep(0, result=False)))
        for _ in range(100):
            if backend.rpc and backend.rpc.proc:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(backend.rpc)

    async def test_codex_native_interrupt_propagates_interrupted_terminal(self):
        backend = Codex(self.context("codex", env={"FIXTURE_CODEX_HANG": "1"}))
        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(backend.run("interrupt me", emit, lambda _detail: asyncio.sleep(0, result=False)))
        for _ in range(100):
            if backend.turn_id:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(backend.turn_id, "turn-fixture")
        await backend.cancel()
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            await task
        await backend.close()

    async def test_codex_steer_is_native_and_bound_to_active_turn(self):
        backend = Codex(self.context("codex", env={"FIXTURE_CODEX_HANG": "1"}))
        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(backend.run("first", emit, lambda _detail: asyncio.sleep(0, result=False)))
        for _ in range(100):
            if backend.turn_id:
                break
            await asyncio.sleep(0.01)
        await backend.steer("steering input")
        self.assertTrue(backend.active)
        await backend.cancel()
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            await task
        await backend.close()

    async def test_cline_uses_plan_json_private_dirs_and_real_session(self):
        log = self.root / "cline-argv.jsonl"
        backend = Cline(self.context("cline", command=self.cline_script, env={"FIXTURE_ARGS_LOG": str(log)}))
        events = await self.collect(backend)
        self.assertIn({"type": "session", "id": "cline-fixture"}, events)
        self.assertIn({"type": "text", "delta": "cline delta"}, events)
        self.assertTrue(any(event.get("type") == "tool_start" for event in events))
        self.assertTrue(any(event.get("type") == "tool_end" for event in events))
        args = json.loads(log.read_text().splitlines()[0])
        self.assertIn("--json", args)
        self.assertIn("--plan", args)
        self.assertNotIn("--yolo", args)
        self.assertNotIn("--auto-approve", args)
        self.assertEqual(args[-2], "--")
        self.assertEqual(args[-1], "test prompt")
        config_index = args.index("--config") + 1
        self.assertTrue(Path(args[config_index]).resolve().is_relative_to(self.state.resolve()))
        self.assertEqual(backend.ctx.session_id, "cline-fixture")
        await backend.close()

    async def test_cline_json_mode_does_not_claim_or_request_native_resume(self):
        backend = Cline(self.context("cline", command=self.cline_script, sid="native-session-123"))
        args = backend.arguments("continue this session")
        self.assertFalse(any(arg == "--id" or arg.startswith("--id=") for arg in args))
        self.assertEqual(args[-2:], ["--", "continue this session"])
        await backend.close()

    async def test_cline_failure_does_not_return_empty_success(self):
        backend = Cline(self.context("cline", command=self.cline_script, env={"FIXTURE_CLINE_ERROR": "1"}))
        with self.assertRaisesRegex(RuntimeError, "failed or aborted"):
            await self.collect(backend)
        await backend.close()

    async def test_cline_empty_result_and_session_switch_fail_closed(self):
        empty = Cline(self.context("cline", command=self.cline_script, env={"FIXTURE_CLINE_EMPTY": "1"}))
        with self.assertRaisesRegex(RuntimeError, "empty response"):
            await self.collect(empty)
        await empty.close()

        switched = Cline(self.context("cline", command=self.cline_script, sid="prior-session", env={"FIXTURE_CLINE_SID": "other-session"}))
        with self.assertRaisesRegex(RuntimeError, "identity changed"):
            await self.collect(switched)
        await switched.close()

    async def test_codex_approval_fails_closed_and_requires_explicit_yes(self):
        backend = Codex(self.context("codex"))
        backend.active = True
        backend.sid = "codex-fixture"
        backend.turn_id = "turn-fixture"
        backend.approve = lambda _detail: asyncio.sleep(0, result=False)
        approval = {"threadId": "codex-fixture", "turnId": "turn-fixture", "command": "anything"}
        self.assertEqual(await backend._server_request("item/commandExecution/requestApproval", approval), {"decision": "decline"})
        backend.approve = lambda _detail: asyncio.sleep(0, result=True)
        self.assertEqual(await backend._server_request("item/fileChange/requestApproval", approval), {"decision": "accept"})
        self.assertEqual(await backend._server_request("unknown/request", {}), {"decision": "decline"})
        await backend.close()

    async def test_deepseek_approval_fails_closed(self):
        backend = DeepSeek(self.context("dsh"))
        self.assertEqual(await backend._server_request("approval/request", {"sessionId": "other"}), {"outcome": "rejected"})
        self.assertEqual(await backend._server_request("approval/request", {"sessionId": None}), {"outcome": "rejected"})
        backend.sid = "active-session"
        backend.active = True
        backend.approve = lambda _detail: asyncio.sleep(0, result=True)
        self.assertEqual(await backend._server_request("approval/request", {"sessionId": "active-session", "toolName": "fixture"}), {"outcome": "allowed-once"})
        backend.active = False
        await backend.close()

    async def test_private_image_refs_are_bounded_and_state_scoped(self):
        attachments = self.state / "attachments"
        attachments.mkdir(mode=0o700)
        ident = "a" * 32
        image = attachments / f"{ident}.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        ctx = self.context("codex", options={"_agw_attachment_files": [{
            "path": str(image), "attachmentId": ident, "mimeType": "image/png"
        }]})
        self.assertEqual(_safe_attachment_files(ctx)[0][0], str(image.resolve()))

        outside = self.root / f"{ident}.png"
        outside.write_bytes(b"outside")
        ctx.options["_agw_attachment_files"] = [{
            "path": str(outside), "attachmentId": ident, "mimeType": "image/png"
        }]
        with self.assertRaisesRegex(ValueError, "outside worker state"):
            _safe_attachment_files(ctx)

    async def test_codex_local_provider_rejects_non_loopback_and_credentials(self):
        state = self.state / "codex"
        state.mkdir(mode=0o700)
        for options in (
            {"provider": "fixture", "api_base": "https://api.example/v1"},
            {"provider": "fixture", "api_base": "http://127.0.0.1:8123/v1?token=bad"},
            {"provider": "fixture", "api_base": "http://127.0.0.1:8123/v1", "api_key_env": "OPENAI_API_KEY"},
        ):
            backend = Codex(self.context("codex", options=options))
            with self.subTest(options=options), self.assertRaises(ValueError):
                backend._configure_provider(state)
        self.assertFalse((state / "config.toml").exists())

    async def test_codex_provider_config_requires_explicit_auth_and_never_overwrites(self):
        state = self.state / "codex"
        state.mkdir(mode=0o700)
        unauthenticated = Codex(self.context("codex", options={"provider": "openai", "api_base": None}))
        with self.assertRaisesRegex(Exception, "authentication is unavailable"):
            unauthenticated._configure_provider(state)

        key_context = self.context("codex", options={"provider": "openai", "api_base": None}, env={"OPENAI_API_KEY": "dummy-explicit-key"})
        Codex(key_context)._configure_provider(state)
        self.assertFalse((state / "config.toml").exists())
        (state / "auth.json").write_text("{}");
        with self.assertRaisesRegex(Exception, "login state"):
            Codex(key_context)._configure_provider(state)
        (state / "auth.json").unlink()
        (state / "config.toml").write_text("model = \\\"operator\\\"\n")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            Codex(key_context)._configure_provider(state)

    async def test_codex_trusted_https_uses_env_name_without_storing_secret(self):
        state = self.state / "codex"
        state.mkdir(mode=0o700)
        context = self.context(
            "codex",
            options={
                "provider": "operator-gateway",
                "api_base": "https://models.example/v1",
                "api_key_env": "OPERATOR_API_KEY",
                "trusted_api_hosts": ["models.example"],
            },
            env={"OPERATOR_API_KEY": "secret-test-marker"},
        )
        Codex(context)._configure_provider(state)
        config_text = (state / "config.toml").read_text()
        self.assertIn('env_key = "OPERATOR_API_KEY"', config_text)
        self.assertNotIn("secret-test-marker", config_text)

    async def test_jsonrpc_timeout_is_bounded_and_safe(self):
        backend = Codex(self.context("codex", options={"_native_rpc_timeout": 0.05}))
        process = _JsonRpcProcess(backend.ctx, [str(self.hang_script)], backend.ctx.env)
        await process.start()
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            await process.request("never/responds")
        await process.stop()

    async def test_jsonrpc_error_response_is_not_forwarded(self):
        process = _JsonRpcProcess(self.context("dsh"), [str(self.script)], {"PATH": os.environ.get("PATH", "")})
        await process.start()
        with self.assertRaisesRegex(RuntimeError, "request failed"):
            await process.request("unknown")
        await process.stop()


if __name__ == "__main__":
    unittest.main()
