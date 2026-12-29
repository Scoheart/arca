"""Host-to-native-adapter tests with deterministic local protocol children."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agw import config
from agw import catalog
from agw.engine import Host


RPC_PEER = r'''#!PYTHON
import json, os, sys
name=os.path.basename(sys.argv[0])
def send(value): print(json.dumps(value,separators=(",",":")),flush=True)
if name.startswith("cline"):
 args=sys.argv[1:]
 data=args[args.index("--data-dir")+1]
 prompt=args[args.index("--")+1]
 counter=os.path.join(data,".fixture-counter")
 try: number=int(open(counter).read())+1
 except Exception: number=1
 open(counter,"w").write(str(number))
 with open(os.path.join(data,"gateway-prompts.jsonl"),"a") as f:
  f.write(json.dumps({"prompt":prompt,"argv":args},ensure_ascii=False)+"\n")
 sid="cline-fixture-"+str(number)
 print(json.dumps({"type":"run_start","event":{"sessionId":sid}}),flush=True)
 print(json.dumps({"type":"run_result","sessionId":sid,"text":"cline final"}),flush=True)
 sys.exit(0)
for raw in sys.stdin:
 try: msg=json.loads(raw)
 except Exception: continue
 method, ident, params=msg.get("method"),msg.get("id"),msg.get("params") or {}
 if method=="initialize": send({"jsonrpc":"2.0","id":ident,"result":{"serverInfo":{"name":"fixture"}}})
 elif method=="thread/start": send({"jsonrpc":"2.0","id":ident,"result":{"thread":{"id":"codex-fixture"}}})
 elif method=="thread/resume": send({"jsonrpc":"2.0","id":ident,"result":{"thread":{"id":params.get("threadId")}}})
 elif method=="turn/start":
  send({"jsonrpc":"2.0","id":ident,"result":{"turn":{"id":"turn-fixture"}}})
  send({"jsonrpc":"2.0","method":"item/agentMessage/delta","params":{"threadId":"codex-fixture","turnId":"turn-fixture","delta":"codex delta"}})
  send({"jsonrpc":"2.0","method":"turn/completed","params":{"threadId":"codex-fixture","turn":{"id":"turn-fixture","status":"completed"}}})
 elif method=="session/start": send({"jsonrpc":"2.0","id":ident,"result":{"sessionId":"dsh-fixture"}})
 elif method=="session/resume": send({"jsonrpc":"2.0","id":ident,"result":{}})
 elif method=="session/query":
  sid=params.get("sessionId") or "dsh-fixture"
  send({"jsonrpc":"2.0","id":ident,"result":{"kind":"prompt","messageId":"msg-1"}})
  send({"jsonrpc":"2.0","method":"session.query.completed","params":{"sessionId":sid,"commandId":"cmd-1","finalResponse":"dsh final","finishReason":"completed"}})
 elif method=="shutdown": send({"jsonrpc":"2.0","id":ident,"result":{}}); sys.exit(0)
 else: send({"jsonrpc":"2.0","id":ident,"error":{"code":-32601,"message":"not found"}})
'''


class NativeGatewayIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="agw-native-host-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.gateway_home = self.root / "gateway"
        self.gateway_home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.script_dir = self.root / "bin"
        self.script_dir.mkdir()

    def test_zcode_and_vibe_only_publish_unconfigurable_native_default(self):
        cfg_path = self.root / "config.toml"
        for kind in ("zcode", "vibe"):
            cfg_path.write_text(
                f'root = {json.dumps(str(self.project))}\nenabled = []\n'
                f'[agents.{kind}]\ncommand = "/fixture"\nmodels = ["custom-model"]\n'
            )
            with patch.object(config, "HOME", self.gateway_home):
                with self.assertRaisesRegex(ValueError, "native default model"):
                    config.Config(cfg_path)
            cfg_path.write_text(
                f'root = {json.dumps(str(self.project))}\nenabled = []\n'
                f'[agents.{kind}]\ncommand = "/fixture"\n'
                f'[agents.{kind}.options]\nmodel = "ignored-model"\n'
            )
            with patch.object(config, "HOME", self.gateway_home):
                with self.assertRaisesRegex(ValueError, "native default model"):
                    config.Config(cfg_path)
            cfg_path.write_text(
                f'root = {json.dumps(str(self.project))}\nenabled = []\n'
                f'[agents.{kind}]\ncommand = "/fixture"\n'
            )
            with patch.object(config, "HOME", self.gateway_home):
                profile = config.Config(cfg_path).profiles[kind]
            self.assertEqual(profile.models, ("",))
            self.assertEqual(profile.default, f"{kind}/default")

    def test_new_native_profiles_keep_each_thread_home_in_private_state(self):
        kinds = (
            "cursor", "amp", "auggie", "codex", "dsh", "cline", "zcode",
            "minimax", "junie", "goose", "vibe", "kiro", "devin",
        )
        homes = []
        with patch.object(config, "HOME", self.gateway_home), patch.object(
            config, "sandbox", return_value=()
        ):
            for kind in kinds:
                profile = config.Profile(kind, kind, kind, "/fixture", self.project, ("",), {})
                state = self.gateway_home / "sessions" / kind / "thread-state"
                state.mkdir(mode=0o700, parents=True)
                context = profile.context(
                    {"cwd": str(self.project), "model": profile.default}, state, None
                )
                private_home = Path(context.env["HOME"])
                self.assertEqual(private_home, state / "home", kind)
                self.assertTrue(private_home.is_dir())
                homes.append(private_home)
        self.assertEqual(len(set(homes)), len(kinds))

    def peer(self, name, source):
        path = self.script_dir / name
        path.write_text(source.replace("#!PYTHON", f"#!{sys.executable}"))
        path.chmod(0o700)
        return str(path)

    def stream_peer(self, kind):
        output = {
            "zcode": json.dumps({"sessionId":"native-session","response":"ZCode reply"}),
            "minimax": "\n".join(json.dumps(x) for x in (
                {"schemaVersion":1,"type":"session.started","sessionId":"native-session"},
                {"schemaVersion":1,"type":"item.updated","sessionId":"native-session","item":{"id":"a","type":"agent_message","text":"MiniMax reply"}},
                {"schemaVersion":1,"type":"item.updated","sessionId":"native-session","item":{"id":"a","type":"agent_message","text":"MiniMax reply"}},
                {"schemaVersion":1,"type":"item.started","sessionId":"native-session","item":{"id":"tool-1","type":"tool_call","name":"read","input":{"path":"fixture"}}},
                {"schemaVersion":1,"type":"item.completed","sessionId":"native-session","item":{"id":"tool-1","type":"tool_call","status":"success","output":"fixture bytes"}},
                {"schemaVersion":1,"type":"turn.completed","sessionId":"native-session","result":{"status":"succeeded"}},
                {"schemaVersion":1,"type":"exec.completed","sessionId":"native-session","result":{"status":"succeeded"}},
            ))+"\n",
            "junie": '{"type":"session","sessionId":"native-session"}\n{"type":"step","text":"Junie reply"}\n{"type":"result","result":"Junie reply","errors":[]}\n',
            "goose": '{"type":"message","message":{"role":"assistant","content":[{"type":"text","text":"Goose reply"}]}}\n{"type":"complete","status":"success","session_id":"native-session"}\n',
            "vibe": '{"type":"system","subtype":"init","session_id":"native-session"}\n{"role":"assistant","content":"Vibe reply"}\n{"type":"result","is_error":false}\n',
            "kiro": '{"type":"assistantResponse","data":{"sessionId":"native-session","content":"Kiro reply"}}\n{"type":"runComplete","data":{"sessionId":"native-session"}}\n',
            "devin": "Devin reply\n",
        }[kind]
        path = self.script_dir / f"{kind}-peer"
        export_fixture = ""
        if kind == "vibe":
            export_fixture = (
                "if '--output-dir' in argv:\n"
                " out=argv[argv.index('--output-dir')+1]\n"
                " os.mkdir(out,0o700) if not os.path.isdir(out) else None\n"
                " fd=os.open(os.path.join(out,'export.json'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)\n"
                " os.write(fd,json.dumps({'outcome':'finished','session_id':'native-session'}).encode())\n"
                " os.close(fd)\n"
            )
        path.write_text(
            f"#!{sys.executable}\nimport json,os,sys\n"
            "argv=sys.argv[1:]; data=sys.stdin.read()\n"
            f"{export_fixture}"
            "if '--export' in argv: open(argv[argv.index('--export')+1],'w').write(json.dumps({'session_id':'native-session'}))\n"
            f"sys.stdout.write({output!r}); sys.stdout.flush()\n"
        )
        path.chmod(0o700)
        return str(path)

    async def run_host_kind(self, kind):
        if kind in {"codex", "dsh", "cline"}:
            command = self.peer(kind, RPC_PEER)
        else:
            command = self.stream_peer(kind)
        options = {"provider": "fixture"} if kind == "dsh" else {}
        if kind == "codex":
            options = {"provider": "fixture", "api_base": "http://127.0.0.1:32177/v1"}
        model = "" if kind in {"zcode", "vibe"} else "fixture-model"
        profile = config.Profile(kind, kind, kind, command, self.project, (model,), options)
        expected = {
            "codex": "codex delta", "dsh": "dsh final", "cline": "cline final",
            "zcode": "ZCode reply", "minimax": "MiniMax reply", "junie": "Junie reply",
            "goose": "Goose reply", "vibe": "Vibe reply", "kiro": "Kiro reply",
            "devin": "Devin reply",
        }[kind]

        class Client:
            def __init__(self):
                self.messages = []

            async def __call__(self, message):
                self.messages.append(message)

        failures = []

        def factory(ctx):
            backend = catalog.create(ctx)
            original = backend.run

            async def capture(*args, **kwargs):
                try:
                    return await original(*args, **kwargs)
                except BaseException as error:
                    failures.append(traceback.format_exc())
                    raise

            backend.run = capture
            return backend

        with patch.object(config, "HOME", self.gateway_home), patch.object(
            __import__("agw.engine", fromlist=["HOME"]), "HOME", self.gateway_home
        ), patch.object(config, "sandbox", return_value=()):
            host = Host(SimpleNamespace(limit=4, approval=1, idle=30), profile, "test", {}, factory)
            try:
                client = Client()
                start_params = {"cwd": str(self.project)}
                if model:
                    start_params["model"] = model
                started = await host.request(client, "thread/start", start_params)
                thread_id = started["thread"]["id"]
                observed = []
                for index in range(2):
                    meta = next(row for row in host.store.list() if row["id"] == thread_id)
                    old_count = len(host.view(meta, include=True)["turns"])
                    await host.request(client, "turn/start", {
                        "threadId": thread_id,
                        "input": [{"type": "text", "text": f"turn {index}"}],
                        "clientUserMessageId": f"{kind}-{index}",
                    })
                    async with asyncio.timeout(6):
                        while True:
                            meta = next(row for row in host.store.list() if row["id"] == thread_id)
                            view = host.view(meta, include=True)
                            if len(view["turns"]) > old_count and view["status"].get("type") in {"idle", "systemError"}:
                                break
                            await asyncio.sleep(0.005)
                    turn = view["turns"][-1]
                    self.assertEqual(view["status"].get("type"), "idle", (kind, client.messages[-4:], failures))
                    self.assertEqual(turn.get("status"), "completed", (kind, turn))
                    self.assertIn(expected, json.dumps(turn, ensure_ascii=False), kind)
                    native_id = host.store.db.execute(
                        "SELECT native FROM threads WHERE id=?", (thread_id,)
                    ).fetchone()[0]
                    self.assertTrue(native_id, kind)
                    observed.append(native_id)
                    if index == 0:
                        await host.release(thread_id)
                if kind == "cline":
                    self.assertNotEqual(observed[0], observed[1], kind)
                    prompt_logs = list(self.gateway_home.rglob("gateway-prompts.jsonl"))
                    self.assertEqual(len(prompt_logs), 1)
                    records = [json.loads(line) for line in prompt_logs[0].read_text().splitlines()]
                    self.assertEqual(len(records), 2)
                    self.assertNotIn("--id", records[1]["argv"])
                    self.assertIn('"role": "user", "text": "turn 0"', records[1]["prompt"])
                    self.assertIn('"role": "assistant", "text": "cline final"', records[1]["prompt"])
                    self.assertIn('"turn 1"', records[1]["prompt"])
                else:
                    self.assertEqual(observed[0], observed[1], kind)
            finally:
                await host.close()

    async def test_host_codex_first_turn_and_cold_resume(self):
        await self.run_host_kind("codex")

    async def test_host_deepseek_first_turn_and_cold_resume(self):
        await self.run_host_kind("dsh")

    async def test_host_cline_first_turn_and_cold_resume(self):
        await self.run_host_kind("cline")

    async def test_host_zcode_first_turn_and_cold_resume(self):
        await self.run_host_kind("zcode")

    async def test_host_minimax_first_turn_and_cold_resume(self):
        await self.run_host_kind("minimax")

    async def test_host_junie_first_turn_and_cold_resume(self):
        await self.run_host_kind("junie")

    async def test_host_goose_first_turn_and_cold_resume(self):
        await self.run_host_kind("goose")

    async def test_host_vibe_first_turn_and_cold_resume(self):
        await self.run_host_kind("vibe")

    async def test_host_kiro_first_turn_and_cold_resume(self):
        await self.run_host_kind("kiro")

    async def test_host_devin_first_turn_and_cold_resume(self):
        await self.run_host_kind("devin")
