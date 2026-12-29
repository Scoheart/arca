"""Codex app-server against a localhost-only synthetic Responses API."""

from __future__ import annotations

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

from agw import config
from agw.backend import Context
from agw.native_rpc import Cline, Codex, DeepSeek
from agw.session_ops import execution_prompt, public_context


class MockResponses:
    def __init__(self):
        self.requests: list[dict] = []
        self.headers: list[dict[str, str]] = []

    async def models(self, _request):
        return web.json_response({"object": "list", "data": [{"id": "mock-model", "object": "model"}]})

    async def responses(self, request):
        body = await request.json()
        self.requests.append(body)
        self.headers.append(dict(request.headers))
        index = len(self.requests)
        answer = f"reply-marker-{index}"
        response_id = f"resp-{index}"
        item_id = f"msg-{index}"
        events = [
            {"type": "response.created", "response": {"id": response_id}},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {"id": item_id, "type": "message", "role": "assistant", "content": []},
            },
            {
                "type": "response.output_text.delta",
                "item_id": item_id,
                "output_index": 0,
                "content_index": 0,
                "delta": answer,
            },
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {
                    "id": item_id,
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": answer}],
                },
            },
            {
                "type": "response.completed",
                "response": {
                    "id": response_id,
                    "status": "completed",
                    "output": [],
                    "usage": {
                        "input_tokens": 3,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens": 2,
                        "output_tokens_details": {"reasoning_tokens": 0},
                        "total_tokens": 5,
                    },
                },
            },
        ]
        stream = web.StreamResponse(
            status=200, headers={"Content-Type": "text/event-stream"}
        )
        await stream.prepare(request)
        for event in events:
            frame = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
            await stream.write(frame.encode())
        await stream.write_eof()
        return stream


@unittest.skipUnless(
    sys.platform == "darwin"
    and shutil.which("codex")
    and Path("/usr/bin/sandbox-exec").exists(),
    "Requires macOS sandbox and installed Codex CLI",
)
class CodexLocalResponses(unittest.IsolatedAsyncioTestCase):
    async def test_first_turn_and_cold_restart_resume_use_local_responses(self):
        with tempfile.TemporaryDirectory(prefix="agw-codex-local-") as td:
            base = Path(td).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            gateway_home = base / "gateway"
            state = gateway_home / "workers/codex/threads/local-test"
            state.mkdir(parents=True)
            mock = MockResponses()
            app = web.Application()
            app.router.add_get("/v1/models", mock.models)
            app.router.add_post("/v1/responses", mock.responses)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            try:
                envvars = {"HOME": str(base / "empty-home"), "PATH": os.environ.get("PATH", "")}
                with patch.dict(os.environ, envvars, clear=True), patch.object(
                    config, "HOME", gateway_home
                ):
                    profile = config.Profile(
                        "codex", "codex", "Codex", shutil.which("codex"), workspace,
                        ("mock-model",), {},
                    )
                    context = profile.context(
                        {"cwd": str(workspace), "model": "mock-model"}, state, None
                    )
                context.model = "mock-model"
                context.options.update(
                    provider="agw-local", api_base=f"http://127.0.0.1:{port}/v1"
                )
                prefix = list(context.prefix)
                prefix[-1] += (
                    '\n(deny network*)'
                    f'\n(allow network-outbound (remote ip "localhost:{port}"))'
                )
                context.prefix = tuple(prefix)

                emitted = []

                async def emit(event):
                    emitted.append(event)

                async def approve(_detail):
                    return False

                first = Codex(context)
                await asyncio.wait_for(first.run("first marker", emit, approve), 60)
                first_process = first.rpc.proc
                first_pid = first_process.pid
                sid = context.session_id
                self.assertTrue(sid)
                self.assertTrue(
                    any(e.get("delta") == "reply-marker-1" for e in emitted),
                    "Codex did not stream the loopback reply",
                )
                await first.close()
                self.assertIsNotNone(first_process.returncode)
                config_path = state / "codex/config.toml"
                self.assertEqual(config_path.stat().st_mode & 0o077, 0)
                provider_config = config_path.read_text()
                self.assertIn('wire_api = "responses"', provider_config)
                self.assertIn('requires_openai_auth = false', provider_config)
                self.assertIn("127.0.0.1", provider_config)

                resumed_context = Context(
                    context.agent,
                    context.cwd,
                    context.state,
                    context.command,
                    dict(context.env),
                    model=context.model,
                    session_id=sid,
                    options=dict(context.options),
                    prefix=context.prefix,
                    workspace_root=context.workspace_root,
                )
                second = Codex(resumed_context)
                emitted.clear()
                await asyncio.wait_for(second.run("third marker", emit, approve), 60)
                self.assertNotEqual(second.rpc.proc.pid, first_pid)
                self.assertTrue(
                    any(e.get("delta") == "reply-marker-2" for e in emitted),
                    "Cold-resumed Codex turn did not reach localhost provider",
                )
                self.assertEqual(len(mock.requests), 2)
                second_body = json.dumps(mock.requests[1], ensure_ascii=False)
                self.assertIn("first marker", second_body)
                self.assertIn("reply-marker-1", second_body)
                self.assertIn("third marker", second_body)
                self.assertNotIn("Authorization", mock.headers[0])
                self.assertNotIn("Authorization", mock.headers[1])
                await second.close()
            finally:
                await runner.cleanup()


class DeepSeekLocalMessages(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        sys.platform == "darwin"
        and shutil.which("dsh")
        and Path("/usr/bin/sandbox-exec").exists(),
        "Requires macOS sandbox and installed DeepSeek Harness CLI",
    )
    async def test_real_sdk_first_turn_and_cold_resume_use_local_messages(self):
        with tempfile.TemporaryDirectory(prefix="agw-dsh-local-") as td:
            base = Path(td).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            gateway_home = base / "gateway"
            state = gateway_home / "workers/dsh/threads/local-test"
            state.mkdir(parents=True)

            calls = []

            async def messages(request):
                body = await request.json()
                calls.append((body, dict(request.headers)))
                marker = f"dsh-reply-{len(calls)}"
                events = [
                    {"type": "message_start", "message": {"type": "message", "role": "assistant", "model": body.get("model", "mock"), "content": [], "usage": {"input_tokens": 3, "output_tokens": 0}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": marker}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 2}},
                    {"type": "message_stop"},
                ]
                response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
                await response.prepare(request)
                for event in events:
                    await response.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                await response.write_eof()
                return response

            app = web.Application()
            app.router.add_post("/anthropic/v1/messages", messages)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "localhost", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]

            try:
                with patch.dict(
                    os.environ,
                    {"HOME": str(base / "empty-home"), "PATH": os.environ.get("PATH", "")},
                    clear=True,
                ), patch.object(config, "HOME", gateway_home):
                    profile = config.Profile(
                        "dsh", "dsh", "DeepSeek", shutil.which("dsh"), workspace,
                        ("deepseek-v4-flash",), {},
                    )
                    context = profile.context(
                        {"cwd": str(workspace), "model": "deepseek-v4-flash"}, state, None
                    )
                context.env["DEEPSEEK_BASE_URL"] = f"http://localhost:{port}/anthropic"
                context.env["DEEPSEEK_API_KEY"] = "agw-local-test-only"
                prefix = list(context.prefix)
                prefix[-1] += (
                    "\n(deny network*)"
                    f'\n(allow network-outbound (remote ip "localhost:{port}"))'
                )
                context.prefix = tuple(prefix)

                emitted = []

                async def emit(event):
                    emitted.append(event)

                async def approve(_detail):
                    return False

                class LoopbackDeepSeek(DeepSeek):
                    def _patch(self, home):
                        path = super()._patch(home)
                        content = path.read_text()
                        content += (
                            "\n- id: llm-deepseek\n"
                            "  config:\n"
                            f'    baseURL: "http://localhost:{port}/anthropic"\n'
                        )
                        path.write_text(content)
                        path.chmod(0o600)
                        return path

                first = LoopbackDeepSeek(context)
                await asyncio.wait_for(first.run("first dsh marker", emit, approve), 90)
                first_process = first.rpc.proc
                sid = context.session_id
                self.assertTrue(sid)
                self.assertTrue(any(event.get("delta") == "dsh-reply-1" for event in emitted))
                await first.close()
                self.assertIsNotNone(first_process.returncode)

                resumed = Context(
                    context.agent, context.cwd, context.state, context.command,
                    dict(context.env), model=context.model, session_id=sid,
                    options=dict(context.options), prefix=context.prefix,
                    workspace_root=context.workspace_root,
                )
                second = LoopbackDeepSeek(resumed)
                emitted.clear()
                await asyncio.wait_for(second.run("second dsh marker", emit, approve), 90)
                self.assertTrue(any(event.get("delta") == "dsh-reply-2" for event in emitted))
                self.assertEqual(len(calls), 2)
                replay = json.dumps(calls[1][0], ensure_ascii=False)
                self.assertIn("first dsh marker", replay)
                self.assertIn("dsh-reply-1", replay)
                self.assertIn("second dsh marker", replay)
                self.assertEqual(calls[0][1].get("x-api-key"), "agw-local-test-only")
                await second.close()
            finally:
                await runner.cleanup()


class ClineLocalOpenAI(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        sys.platform == "darwin"
        and shutil.which("cline")
        and Path("/usr/bin/sandbox-exec").exists(),
        "Requires macOS sandbox and installed Cline CLI",
    )
    async def test_real_cli_plan_mode_stops_at_untrusted_workspace_without_auto_trust(self):
        with tempfile.TemporaryDirectory(prefix="agw-cline-local-") as td:
            base = Path(td).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            gateway_home = base / "gateway"
            state = gateway_home / "workers/cline/threads/local-test"
            state.mkdir(parents=True)
            requests = []

            async def chat_completions(request):
                body = await request.json()
                requests.append((body, dict(request.headers)))
                marker = f"cline-reply-{len(requests)}"
                response = web.StreamResponse(
                    status=200, headers={"Content-Type": "text/event-stream"}
                )
                await response.prepare(request)
                chunk = {
                    "id": f"chatcmpl-{len(requests)}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "mock-model",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": marker}, "finish_reason": None}],
                }
                await response.write(f"data: {json.dumps(chunk)}\n\n".encode())
                done = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                await response.write(f"data: {json.dumps(done)}\n\n".encode())
                await response.write(b"data: [DONE]\n\n")
                await response.write_eof()
                return response

            async def responses_api(request):
                body = await request.json()
                requests.append((body, dict(request.headers)))
                marker = f"cline-reply-{len(requests)}"
                response_id = f"resp-{len(requests)}"
                item_id = f"msg-{len(requests)}"
                events = [
                    {"type": "response.created", "response": {"id": response_id, "created_at": 1, "model": "mock-model"}},
                    {"type": "response.output_item.added", "output_index": 0, "item": {"id": item_id, "type": "message", "role": "assistant", "content": []}},
                    {"type": "response.output_text.delta", "item_id": item_id, "output_index": 0, "content_index": 0, "delta": marker},
                    {"type": "response.output_text.done", "item_id": item_id, "output_index": 0, "content_index": 0, "text": marker},
                    {"type": "response.output_item.done", "output_index": 0, "item": {"id": item_id, "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": marker}]}},
                    {"type": "response.completed", "response": {"id": response_id, "status": "completed", "output": [], "usage": {"input_tokens": 3, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 2, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 5}}},
                ]
                response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
                await response.prepare(request)
                for event in events:
                    await response.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                await response.write_eof()
                return response

            async def model_list(request):
                requests.append(({"models": request.method + " " + request.path}, dict(request.headers)))
                return web.json_response({"object": "list", "data": [{"id": "mock-model", "object": "model"}]})

            async def unmatched(request):
                label = request.method + " " + request.path
                requests.append(({"unmatched": label}, dict(request.headers)))
                return web.json_response({"error": {"message": "unmatched loopback route: " + label}}, status=404)

            app = web.Application()
            app.router.add_post("/v1/chat/completions", chat_completions)
            app.router.add_post("/v1/responses", responses_api)
            app.router.add_get("/v1/models", model_list)
            app.router.add_get("/models", model_list)
            app.router.add_route("*", "/{tail:.*}", unmatched)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]

            try:
                with patch.dict(
                    os.environ,
                    {"HOME": str(base / "empty-home"), "PATH": os.environ.get("PATH", "")},
                    clear=True,
                ), patch.object(config, "HOME", gateway_home):
                    profile = config.Profile(
                        "cline", "cline", "Cline", shutil.which("cline"), workspace,
                        ("mock-model",), {"provider": "openai-native"},
                    )
                    context = profile.context(
                        {"cwd": str(workspace), "model": "mock-model"}, state, None
                    )
                prefix = list(context.prefix)
                prefix[-1] += (
                    "\n(deny network*)"
                    f'\n(allow network-outbound (remote ip "localhost:{port}"))'
                )
                context.prefix = tuple(prefix)
                cline_root = state / "cline"
                config_dir = cline_root / "config"
                data_dir = cline_root / "data"
                config_dir.mkdir(parents=True, mode=0o700)
                data_dir.mkdir(parents=True, mode=0o700)

                auth = await context.launch(
                    [
                        context.command,
                        "auth",
                        "--provider",
                        "openai-native",
                        "--apikey",
                        "agw-local-test-only",
                        "--modelid",
                        "mock-model",
                        "--baseurl",
                        f"http://127.0.0.1:{port}/v1",
                        "--config",
                        str(config_dir),
                        "--data-dir",
                        str(data_dir),
                    ],
                    stdin=False,
                    stdout=True,
                    stderr=True,
                    limit=256 * 1024,
                )
                auth_out, auth_err = await asyncio.wait_for(auth.communicate(), 15)
                self.assertEqual(
                    auth.returncode,
                    0,
                    (auth_out + auth_err).decode("utf-8", "replace")[:1000],
                )

                emitted = []

                async def emit(event):
                    emitted.append(event)

                async def approve(_detail):
                    return False

                stderr_lines = []

                class DiagnosticCline(Cline):
                    async def _drain_stderr(self, process):
                        if process.stderr:
                            while line := await process.stderr.readline():
                                stderr_lines.append(line.decode("utf-8", "replace")[:500])

                first = DiagnosticCline(context)
                try:
                    await asyncio.wait_for(first.run("first cline marker", emit, approve), 90)
                except RuntimeError as exc:
                    self.assertEqual(str(exc), "Cline CLI exited with an error")
                else:
                    self.fail("Cline unexpectedly bypassed the explicit workspace trust boundary")
                diagnostics = "".join(stderr_lines)
                self.assertIn("not a trusted folder", diagnostics)
                self.assertEqual(requests, [], "Cline reached the localhost provider before trust")
            finally:
                await runner.cleanup()

    @unittest.skipUnless(
        sys.platform == "darwin"
        and shutil.which("cline")
        and Path("/usr/bin/sandbox-exec").exists(),
        "Requires macOS sandbox and installed Cline CLI",
    )
    async def test_real_cli_plan_turns_replay_public_history_after_process_restart(self):
        with tempfile.TemporaryDirectory(prefix="agw-cline-local-trusted-fixture-") as td:
            base = Path(td).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            gateway_home = base / "gateway"
            state = gateway_home / "workers/cline/threads/local-test"
            state.mkdir(parents=True)
            requests = []

            async def chat_completions(request):
                body = await request.json()
                requests.append((body, dict(request.headers)))
                marker = f"cline-reply-{len(requests)}"
                response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
                await response.prepare(request)
                chunk = {
                    "id": f"chatcmpl-{len(requests)}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "mock-model",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": marker}, "finish_reason": None}],
                }
                await response.write(f"data: {json.dumps(chunk)}\n\n".encode())
                done = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                await response.write(f"data: {json.dumps(done)}\n\n".encode())
                await response.write(b"data: [DONE]\n\n")
                await response.write_eof()
                return response

            async def unmatched(request):
                requests.append(({"unmatched": request.method + " " + request.path}, dict(request.headers)))
                return web.json_response({"error": {"message": "unmatched loopback route"}}, status=404)

            app = web.Application()
            app.router.add_post("/v1/chat/completions", chat_completions)
            async def responses_api(request):
                body = await request.json()
                requests.append((body, dict(request.headers)))
                marker = f"cline-reply-{len(requests)}"
                response_id = f"resp-{len(requests)}"
                item_id = f"msg-{len(requests)}"
                events = [
                    {"type": "response.created", "response": {"id": response_id, "created_at": 1, "model": "mock-model"}},
                    {"type": "response.output_item.added", "output_index": 0, "item": {"id": item_id, "type": "message", "role": "assistant", "content": []}},
                    {"type": "response.output_text.delta", "item_id": item_id, "output_index": 0, "content_index": 0, "delta": marker},
                    {"type": "response.output_item.done", "output_index": 0, "item": {"id": item_id, "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": marker}]}},
                    {"type": "response.completed", "response": {"id": response_id, "status": "completed", "output": [], "usage": {"input_tokens": 3, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 2, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 5}}},
                ]
                response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
                await response.prepare(request)
                for event in events:
                    await response.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                await response.write_eof()
                return response

            app.router.add_post("/v1/responses", responses_api)
            app.router.add_route("*", "/{tail:.*}", unmatched)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]

            try:
                with patch.dict(
                    os.environ,
                    {"HOME": str(base / "empty-home"), "PATH": os.environ.get("PATH", "")},
                    clear=True,
                ), patch.object(config, "HOME", gateway_home):
                    profile = config.Profile(
                        "cline", "cline", "Cline", shutil.which("cline"), workspace,
                        ("mock-model",), {"provider": "openai-native"},
                    )
                    context = profile.context(
                        {"cwd": str(workspace), "model": "mock-model"}, state, None
                    )
                # Trust is granted only to this newly created temporary
                # fixture through Cline's own documented environment switch.
                # It does not enter the production adapter or user config.
                context.env["CLINE_TRUST_WORKSPACE"] = "1"
                prefix = list(context.prefix)
                prefix[-1] += (
                    "\n(deny network*)"
                    f'\n(allow network-outbound (remote ip "localhost:{port}"))'
                )
                context.prefix = tuple(prefix)
                config_dir = state / "cline/config"
                data_dir = state / "cline/data"
                config_dir.mkdir(parents=True, mode=0o700)
                data_dir.mkdir(parents=True, mode=0o700)
                auth = await context.launch(
                    [context.command, "auth", "--provider", "openai-native", "--apikey", "agw-local-test-only", "--modelid", "mock-model", "--baseurl", f"http://127.0.0.1:{port}/v1", "--config", str(config_dir), "--data-dir", str(data_dir)],
                    stdin=False,
                    stdout=True,
                    stderr=True,
                    limit=256 * 1024,
                )
                auth_out, auth_err = await asyncio.wait_for(auth.communicate(), 15)
                self.assertEqual(auth.returncode, 0, (auth_out + auth_err).decode("utf-8", "replace")[:1000])

                emitted = []

                async def emit(event):
                    emitted.append(event)

                async def approve(_detail):
                    return False

                stderr_lines = []

                class DiagnosticCline(Cline):
                    async def _drain_stderr(self, process):
                        if process.stderr:
                            while line := await process.stderr.readline():
                                stderr_lines.append(line.decode("utf-8", "replace")[:500])

                first = DiagnosticCline(context)
                await asyncio.wait_for(first.run("first cline marker", emit, approve), 90)
                sid = context.session_id
                self.assertTrue(sid)
                self.assertTrue(any(event.get("delta") == "cline-reply-1" for event in emitted))
                self.assertGreaterEqual(len(requests), 1)
                self.assertIn("input", requests[0][0])
                first_events = list(emitted)

                resumed = Context(
                    context.agent,
                    context.cwd,
                    context.state,
                    context.command,
                    dict(context.env),
                    model=context.model,
                    session_id=sid,
                    options=dict(context.options),
                    prefix=context.prefix,
                    workspace_root=context.workspace_root,
                )
                second = DiagnosticCline(resumed)
                emitted.clear()
                first_answer = "".join(
                    event.get("delta", "")
                    for event in first_events
                    if event.get("type") == "text"
                )
                self.assertEqual(first_answer, "cline-reply-1")
                prior = public_context(
                    [
                        {
                            "id": "turn-first",
                            "items": [
                                {
                                    "type": "userMessage",
                                    "content": [{"type": "text", "text": "first cline marker"}],
                                },
                                {"type": "agentMessage", "text": first_answer},
                            ],
                        }
                    ],
                    compact=True,
                )
                replayed_prompt = execution_prompt(
                    {"_executionContext": prior}, "second cline marker"
                )
                await asyncio.wait_for(second.run(replayed_prompt, emit, approve), 90)
                sid2 = resumed.session_id
                self.assertTrue(sid2)
                self.assertNotEqual(sid2, sid)
                self.assertTrue(any(event.get("delta") == "cline-reply-2" for event in emitted))
                self.assertEqual(len(requests), 2)
                replay = json.dumps(requests[-1][0], ensure_ascii=False)
                self.assertIn("first cline marker", replay)
                self.assertIn("cline-reply-1", replay)
                self.assertIn("second cline marker", replay)
                await second.close()
            finally:
                await runner.cleanup()


if __name__ == "__main__":
    unittest.main()
