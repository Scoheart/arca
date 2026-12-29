"""Independent native adapter parity checks using local protocol peers only."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web
from agw.backend import Backend, Context
from agw import catalog, cli_backends, droid, messages, native
from agw import native_rpc, native_stream, native_vendor


# Fixed expectations are intentionally independent of catalog.ADAPTERS and
# backend declarations: changes to production declarations must fail here.
EXPECTED = {
    "opencode": (native.OpenCode, frozenset({"resume", "approve"})),
    "freehand": (native.Freehand, frozenset({"resume", "steer", "approve", "queue"})),
    "kimi": (native.Kimi, frozenset({"resume", "steer", "approve"})),
    "claude": (cli_backends.SDKBackend, frozenset({"resume", "approve", "steer", "queue"})),
    "qoder": (cli_backends.SDKBackend, frozenset({"resume", "approve", "steer", "queue"})),
    "codebuddy": (cli_backends.SDKBackend, frozenset({"resume", "approve", "steer", "queue"})),
    "pi": (cli_backends.Pi, frozenset({"resume", "steer", "queue"})),
    "gemini": (cli_backends.Gemini, frozenset({"resume"})),
    "antigravity": (cli_backends.Antigravity, frozenset({"resume"})),
    "droid": (droid.Droid, frozenset({"resume", "approve"})),
    "copilot": (cli_backends.Copilot, frozenset({"resume", "approve", "steer", "queue"})),
    "qwen": (messages.Qwen, frozenset({"resume", "approve"})),
    "kilo": (native.Kilo, frozenset({"resume", "approve"})),
    "grok": (messages.Grok, frozenset({"resume"})),
    "cursor": (native_vendor.Cursor, frozenset({"resume"})),
    "amp": (native_vendor.Amp, frozenset({"resume"})),
    "auggie": (native_vendor.Auggie, frozenset({"resume"})),
    "codex": (native_rpc.Codex, frozenset({"resume", "steer", "approve"})),
    "dsh": (native_rpc.DeepSeek, frozenset({"resume", "approve"})),
    "cline": (native_rpc.Cline, frozenset()),
    "zcode": (native_stream.ZCode, frozenset({"resume"})),
    "minimax": (native_stream.MiniMax, frozenset({"resume"})),
    "junie": (native_stream.Junie, frozenset({"resume"})),
    "goose": (native_stream.Goose, frozenset({"resume"})),
    "vibe": (native_stream.Vibe, frozenset({"resume"})),
    "kiro": (native_stream.Kiro, frozenset({"resume"})),
    "devin": (native_stream.Devin, frozenset({"resume"})),
}

# Fixed product support set, independent of the implementation table. The
# shared compatibility test must fail if an adapter is silently omitted.
FULL_KINDS = frozenset({
    "opencode", "freehand", "kimi", "claude", "qoder", "codebuddy",
    "pi", "gemini", "antigravity", "droid", "copilot", "qwen", "kilo",
    "grok", "cursor", "amp", "auggie", "codex", "dsh", "cline",
    "zcode", "minimax", "junie", "goose", "vibe", "kiro", "devin",
})


class NativeParity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agw-native-parity-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.events = []

    def ctx(self, agent, command="/unused"):
        return Context(agent, self.root, self.root, str(command), {
            "PATH": os.environ.get("PATH", ""), "HOME": str(self.root),
            "PARITY_FIXTURE_LOG": str(self.root / "sdk-fixture.jsonl"),
        })

    async def emit(self, event):
        self.events.append(event)

    def test_fixed_full_catalogue_contains_all_twenty_seven_kinds(self):
        self.assertEqual(set(catalog.ADAPTERS) - {"echo"}, FULL_KINDS)

    async def deny(self, _event):
        return False

    def script(self, source):
        path = self.root / "native-peer"
        path.write_text("#!" + sys.executable + "\n" + source)
        path.chmod(0o700)
        return str(path)

    def test_factory_routes_every_native_kind_to_expected_implementation(self):
        self.assertEqual(set(catalog.ADAPTERS) - {"echo"}, set(EXPECTED))
        for kind, (implementation, capabilities) in EXPECTED.items():
            with self.subTest(kind=kind):
                backend = catalog.create(self.ctx(kind))
                self.assertIs(type(backend), implementation)
                self.assertEqual(backend.capabilities, capabilities)
                self.assertEqual(
                    bool(getattr(backend, "requires_public_history", False)),
                    kind == "cline",
                )
                self.assertEqual(
                    type(backend).steer is not Backend.steer,
                    "steer" in capabilities,
                )

    async def test_sdk_native_steer_is_sent_and_turn_events_are_projected(self):
        if not shutil.which("node"):
            self.skipTest("Node.js unavailable")
        sdk_dir = self.root / "sdk"
        sdk_dir.mkdir()
        source = Path(__file__).resolve().parents[1] / "sdk"
        shutil.copy(source / "bridge.mjs", sdk_dir / "bridge.mjs")
        shutil.copy(source / "qoder-transport.mjs", sdk_dir / "qoder-transport.mjs")
        modules = sdk_dir / "node_modules"
        package = modules / "@qoder-ai" / "qoder-agent-sdk"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"type":"module","exports":"./index.mjs"}')
        fixture_source = """
import {appendFileSync} from 'node:fs';
const log=(o)=>appendFileSync(process.env.PARITY_FIXTURE_LOG,JSON.stringify(o)+'\\n');
export function qodercliAuth(){return {type:'qodercli'};}
export function accessTokenFromEnv(){return {type:'accessToken',accessToken:'fixture-only'};}
export async function* query({prompt,options}) {
  let index=0;
  for await (const input of prompt) {
    log({input:input.message.content,resume:options.resume||null,model:options.model||null,
         hasTransport:!!options.transport,permissionMode:options.permissionMode});
    const sid='sdk-fixture-session';
    yield {type:'stream_event',session_id:sid,event:{type:'content_block_delta',delta:{type:'text_delta',text:index?'follow-up':'ready'}}};
    const allowed=await options.canUseTool('Bash',{command:'synthetic'});
    log({approval:allowed.behavior});
    yield {type:'assistant',session_id:sid,message:{content:[{type:'tool_use',id:'fixture-tool-'+index,name:'Bash',input:{command:'synthetic'}}]}};
    yield {type:'user',session_id:sid,message:{content:[{type:'tool_result',tool_use_id:'fixture-tool-'+index,content:'synthetic result'}]}};
    yield {type:'result',subtype:'success',session_id:sid};
    index++;
  }
}
"""
        (package / "index.mjs").write_text(fixture_source)
        codebuddy_package = modules / "@tencent-ai" / "agent-sdk"
        codebuddy_package.mkdir(parents=True)
        (codebuddy_package / "package.json").write_text('{"type":"module","exports":"./index.mjs"}')
        (codebuddy_package / "index.mjs").write_text(fixture_source)
        # The production bridge constructs this path for CodeBuddy. A local
        # placeholder records the requested executable without running a CLI.
        codebuddy_cli = codebuddy_package / "cli/dist/codebuddy-headless.js"
        codebuddy_cli.parent.mkdir(parents=True)
        codebuddy_cli.write_text("// local fixture placeholder\\n")
        bridge = sdk_dir / "bridge.mjs"
        for kind in ("qoder", "codebuddy"):
            with self.subTest(kind=kind), patch.object(cli_backends, "SDK", bridge):
                self.events = []
                ready = asyncio.Event()
                approval_seen = asyncio.Event()
                allow_prompt_to_continue = asyncio.Event()

                async def collect(event):
                    self.events.append(event)
                    if event.get("delta") == "ready":
                        ready.set()

                async def decide(event):
                    self.assertEqual(event["reason"], "Bash")
                    approval_seen.set()
                    if not allow_prompt_to_continue.is_set():
                        await allow_prompt_to_continue.wait()
                    return False

                backend = catalog.create(self.ctx(kind, "native-cli"))
                backend.ctx.session_id = "resume-fixture"
                task = asyncio.create_task(backend.run("initial", collect, decide))
                try:
                    await asyncio.wait_for(ready.wait(), 4)
                    await asyncio.wait_for(approval_seen.wait(), 4)
                    await backend.steer("follow-up")
                    allow_prompt_to_continue.set()
                    await asyncio.wait_for(task, 4)
                finally:
                    allow_prompt_to_continue.set()
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                self.assertIn({"type": "text", "delta": "follow-up"}, self.events)
                self.assertEqual(
                    [event["id"] for event in self.events if event["type"] == "session"],
                    ["sdk-fixture-session"],
                )
                self.assertIsNone(backend.proc)
                log = [json.loads(line) for line in (self.root / "sdk-fixture.jsonl").read_text().splitlines()]
                self.assertEqual([row["input"] for row in log if "input" in row], ["initial", "follow-up"])
                self.assertTrue(all(row["resume"] == "resume-fixture" for row in log if "input" in row))
                self.assertEqual([row["approval"] for row in log if "approval" in row], ["deny", "deny"])
                if kind == "qoder":
                    self.assertTrue(all(row["hasTransport"] for row in log if "input" in row))
                (self.root / "sdk-fixture.jsonl").unlink()

    async def test_grok_native_stdin_and_stream_output(self):
        sid = "34e18ec2-435d-4d72-a5a8-0ff2ce7f5062"
        command = self.script(f"""
import json, sys
prompt=sys.stdin.read()
assert prompt == 'synthetic grok prompt'
for event in [
 {{'type':'system','subtype':'init','session_id':'{sid}'}},
 {{'type':'stream_event','event':{{'type':'content_block_delta','delta':{{'type':'text_delta','text':'grok reply'}}}}}},
 {{'type':'result','subtype':'success','session_id':'{sid}','result':'grok reply'}},
]: print(json.dumps(event), flush=True)
""")
        backend = catalog.create(self.ctx("grok", command))
        await asyncio.wait_for(backend.run("synthetic grok prompt", self.emit, self.deny), 4)
        self.assertIn({"type": "session", "id": sid}, self.events)
        self.assertIn({"type": "text", "delta": "grok reply"}, self.events)
        self.assertIsNone(backend.proc)

    async def test_opencode_family_protocol_and_approval(self):
        for kind in ("opencode", "kilo"):
            with self.subTest(kind=kind):
                pending = asyncio.Queue()
                replies = []
                app = web.Application()

                async def create_session(_request):
                    return web.json_response({"id": "wire-session"})

                async def event_stream(request):
                    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
                    await response.prepare(request)
                    while True:
                        event = await pending.get()
                        await response.write(("data: " + json.dumps(event) + "\n\n").encode())
                        if event["type"] == "session.idle":
                            return response

                async def prompt(_request):
                    for kind_name, properties in (
                        ("message.updated", {"info": {"id": "a", "role": "assistant", "sessionID": "wire-session"}}),
                        ("message.part.updated", {"part": {"id": "p", "messageID": "a", "sessionID": "wire-session", "type": "text", "text": "wire reply"}}),
                        ("permission.asked", {"sessionID": "wire-session", "id": "p1", "permission": "bash", "patterns": ["synthetic"]}),
                    ):
                        await pending.put({"type": kind_name, "properties": properties})
                    return web.Response(status=204)

                async def permission(request):
                    replies.append(await request.json())
                    await pending.put({"type": "session.idle", "properties": {"sessionID": "wire-session"}})
                    return web.json_response(True)

                app.router.add_post("/session", create_session)
                app.router.add_get("/event", event_stream)
                app.router.add_post("/session/wire-session/prompt_async", prompt)
                app.router.add_post("/permission/p1/reply", permission)
                runner = web.AppRunner(app, access_log=None)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                self.addAsyncCleanup(runner.cleanup)
                backend = catalog.create(self.ctx(kind))
                backend.base = "http://127.0.0.1:" + str(site._server.sockets[0].getsockname()[1])
                backend.http = aiohttp.ClientSession()
                self.addAsyncCleanup(backend.close)
                events = []

                async def collect(event):
                    events.append(event)

                async def deny(_request):
                    return False

                await asyncio.wait_for(backend.run("synthetic", collect, deny), 4)
                self.assertIn({"type": "session", "id": "wire-session"}, events)
                self.assertIn({"type": "text", "delta": "wire reply"}, events)
                self.assertEqual(replies, [{"reply": "reject"}])


if __name__ == "__main__":
    unittest.main()
