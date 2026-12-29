"""Offline contract checks for the Copilot SDK bridge."""

import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

from agw import config, engine

try:
    from . import native_conversation as native
except ImportError:
    import native_conversation as native


BRIDGE = Path(__file__).resolve().parents[1] / "sdk/copilot.mjs"


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class CopilotBridgeTests(unittest.TestCase):
    def test_sdk_contract_without_network(self):
        script = r"""
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
const { runCopilot } = await import(pathToFileURL(process.argv[1]));
const events = [], decisions = [], prompts = ['first', 'second'];
let options, clientOptions, resumed, disconnected = 0, stopped = 0;
class Client {
  constructor(opts) { clientOptions = opts; }
  async createSession(opts) { options = opts; return this.session(); }
  async resumeSession(id, opts) { resumed = id; options = opts; return this.session(); }
  session() {
    let listener;
    return {
      sessionId: 'synthetic-session',
      on(fn) { listener = fn; return () => {}; },
      async sendAndWait({ prompt }) {
        assert.ok(prompt);
        decisions.push(await options.onPermissionRequest({kind:'shell', fullCommandText:'synthetic'}));
        decisions.push(await options.onPermissionRequest({kind:'unknown'}));
        listener({type:'assistant.message_delta',data:{deltaContent:'hello'}});
        listener({type:'assistant.message',data:{content:'hello'}});
        listener({type:'tool.execution_start',data:{toolCallId:'t',toolName:'shell',arguments:{}}});
        listener({type:'tool.execution_complete',data:{toolCallId:'t',success:false}});
        return {data:{content:'hello'}};
      },
      async disconnect() { disconnected++; },
    };
  }
  async stop() { stopped++; }
}
const io = {
  emit: e => events.push(e),
  approve: async () => true,
  nextPrompt: async () => prompts.shift(),
  hasPrompt: () => prompts.length > 0,
};
await runCopilot({cwd:'/tmp',model:'test',session:'existing'}, {CopilotClient:Client}, io,
  {COPILOT_ACCESS_TOKEN:'synthetic'});
assert.equal(resumed, 'existing');
assert.equal(clientOptions.useLoggedInUser, false);
assert.equal(clientOptions.gitHubToken, 'synthetic');
assert.equal(options.streaming, true);
assert.equal((await options.hooks.onPreToolUse({toolName:'bash',toolArgs:{command:'synthetic'}})).permissionDecision, 'allow');
assert.equal((await options.hooks.onPreToolUse({toolName:'invalid/name'})).permissionDecision, 'deny');
assert.deepEqual(decisions.map(x=>x.kind), ['approve-once','reject','approve-once','reject']);
assert.equal((await options.onElicitationRequest()).action, 'decline');
assert.equal((await options.onMcpAuthRequest()).kind, 'rejected');
assert.equal(events.filter(x=>x.type==='text').length, 2);
assert.equal(events.filter(x=>x.type==='tool_start').length, 2);
assert.equal(events.filter(x=>x.type==='tool_end').length, 2);
assert.equal(disconnected, 1); assert.equal(stopped, 1);
await assert.rejects(runCopilot({cwd:'/tmp'}, {CopilotClient:Client}, io, {}),
  e=>e.code==='login_required');
await assert.rejects(runCopilot({cwd:'/tmp',model:'test'}, {CopilotClient:Client}, io,
  {OPENAI_API_KEY:'synthetic',OPENAI_BASE_URL:'http://example.invalid'}));
const byokPrompts = ['test'];
await runCopilot({cwd:'/tmp',model:'test'}, {CopilotClient:Client},
  {...io,nextPrompt:async()=>byokPrompts.shift(),hasPrompt:()=>false},
  {OPENAI_API_KEY:'synthetic',OPENAI_BASE_URL:'http://127.0.0.1:1234/v1'});
assert.equal(options.provider.type, 'openai');
assert.equal(options.provider.baseUrl, 'http://127.0.0.1:1234/v1');
assert.equal(clientOptions.useLoggedInUser, false);
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp}
            cmd = ["node", "--input-type=module", "-e", script, str(BRIDGE)]
            sandbox = Path("/usr/bin/sandbox-exec")
            if sys.platform == "darwin" and sandbox.is_file():
                cmd = [
                    str(sandbox),
                    "-p",
                    "(version 1)(allow default)(deny network*)",
                    *cmd,
                ]
            result = subprocess.run(
                cmd, env=env, capture_output=True, text=True, timeout=20
            )
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])


@unittest.skipUnless(
    sys.platform == "darwin"
    and Path("/usr/bin/sandbox-exec").is_file()
    and (BRIDGE.parent / "node_modules/@github/copilot-sdk/package.json").is_file()
    and shutil.which("node"),
    "macOS sandbox and installed Copilot SDK required",
)
class CopilotLocalTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_byok_mobile_first_send_and_resume(self):
        temp = tempfile.TemporaryDirectory(prefix="agw-copilot-mobile-")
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
        calls = []
        tool_found = False

        async def model(request):
            nonlocal tool_found
            if request.method != "POST" or not request.path.endswith(
                "/chat/completions"
            ):
                return web.Response(status=404)
            body = await request.json()
            messages = body.get("messages", [])
            calls.append(
                {
                    "again": any(
                        "again" in str(m.get("content", "")) for m in messages
                    ),
                    "tool_result": any(m.get("role") == "tool" for m in messages),
                }
            )
            tools = body.get("tools") or []
            shell = next(
                (
                    t.get("function", {})
                    for t in tools
                    if t.get("function", {}).get("name", "").lower()
                    in ("bash", "shell", "run_shell")
                ),
                None,
            )
            if len(calls) == 1 and shell:
                tool_found = True
                props = shell.get("parameters", {}).get("properties", {})
                arguments = {
                    k: "printf synthetic > marker.txt"
                    for k in ("command", "cmd")
                    if k in props
                }
                if "description" in props:
                    arguments["description"] = "Synthetic permission check"
                delta = {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_synthetic",
                            "type": "function",
                            "function": {
                                "name": shell["name"],
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ]
                }
                finish = "tool_calls"
            else:
                delta, finish = {"content": "synthetic reply"}, "stop"
            common = {
                "id": "synthetic",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "synthetic-model",
            }
            chunks = [
                {
                    **common,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                },
                {
                    **common,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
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
        command = config.resolve_command("copilot", {})
        self.assertTrue(command, "Bundled Copilot runtime required")
        profile = config.Profile(
            "copilot", "copilot", "Copilot", command, project, ("synthetic-model",), {}
        )
        original_context = config.Profile.context

        def local_context(p, *args, **kwargs):
            ctx = original_context(p, *args, **kwargs)
            ctx.env.update(
                OPENAI_API_KEY="synthetic-only",
                OPENAI_BASE_URL=f"http://127.0.0.1:{port}/v1",
            )
            native.loopback_only(ctx)
            return ctx

        with patch.object(config.Profile, "context", local_context):
            host = engine.Host(
                SimpleNamespace(limit=2, approval=5, idle=60), profile, "test", {}
            )
            try:
                approvals = await native.conversation(self, host, home)
                self.assertTrue(
                    tool_found, "No shell tool exposed to the synthetic model"
                )
                self.assertFalse(
                    any(base.rglob("marker.txt")), "Denied tool wrote a file"
                )
                self.assertTrue(
                    any(c["tool_result"] for c in calls), "No denied tool result"
                )
                self.assertTrue(approvals, "No permission request was surfaced")
                self.assertTrue(any(c["again"] for c in calls), "No resumed request")
                self.assertFalse(
                    any(base.rglob("marker.txt")), "Denied tool wrote a file"
                )
            finally:
                await host.close()
