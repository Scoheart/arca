import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw.backend import Context
from agw import cli_backends as cli


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.root)}
        self.events = []

    def script(self, source):
        path = self.root / "native"
        path.write_text("#!" + sys.executable + "\n" + source)
        path.chmod(0o700)
        return str(path)

    def context(self, agent, command):
        return Context(agent, self.root, self.root, command, self.env)

    async def emit(self, e):
        self.events.append(e)

    async def approve(self, e):
        return False

    def test_pi_gmail_pacing_also_applies_to_temporary_sessions(self):
        for temporary in (False, True):
            ctx = self.context("pi", "pi")
            ctx.options["_temporary"] = temporary
            args = cli.Pi(ctx).arguments()
            extension = Path(args[args.index("--extension") + 1])
            self.assertTrue(extension.is_file())
            self.assertEqual(extension.name, "pi_gmail.mjs")

    async def test_pi_rpc(self):
        command = self.script("""
import sys,json
def emit(x): print(json.dumps(x), flush=True)
for line in sys.stdin:
 e=json.loads(line)
 if e['type']=='get_state':
  emit(dict(type='response', id=e['id'], success=True, data={'sessionFile':'native-session'}))
 elif e['type']=='prompt':
  emit(dict(type='response',id='prompt',success=True))
  emit(dict(type='message_update',assistantMessageEvent=dict(type='text_delta',delta='hello')))
  emit(dict(type='tool_execution_start',toolCallId='t',toolName='read',args={}))
  emit(dict(type='tool_execution_end',toolCallId='t',result='ok'))
  emit(dict(type='agent_settled'))
""")
        backend = cli.create(self.context("pi", command))
        await asyncio.wait_for(backend.run("test", self.emit, self.approve), 5)
        self.assertIsNone(backend.proc)
        self.assertIn({"type": "text", "delta": "hello"}, self.events)
        self.assertTrue(any(e["type"] == "tool_end" for e in self.events))
        self.assertTrue(any(e["type"] == "session" for e in self.events))

    async def test_pi_large_nested_results_leave_room_for_answer(self):
        command = self.script("""
import sys,json
assert '--no-session' in sys.argv and '--session-dir' not in sys.argv and '--session' not in sys.argv
def emit(**event): print(json.dumps(event, ensure_ascii=False), flush=True)
for line in sys.stdin:
 e=json.loads(line)
 if e['type']=='get_state':
  emit(type='response',id=e['id'],success=True,data={'sessionFile':'ignore'})
 if e['type']=='prompt':
  for i in range(40):
   k=str(i)
   data=dict(content=[dict(type='text',text='中文'*25000)],details={'secret':'never render'})
   emit(type='tool_execution_start',toolCallId=k,toolName='mcp__omni__invoke_tool',args={})
   emit(type='tool_execution_update',toolCallId=k,partialResult=data)
   emit(type='tool_execution_end',toolCallId=k,result=data)
  emit(type='message_update',assistantMessageEvent=dict(type='text_delta',delta='answer'))
  emit(type='agent_settled')
""")
        ctx = self.context("pi", command)
        ctx.options["_temporary"] = True
        backend = cli.create(ctx)
        await asyncio.wait_for(backend.run("test", self.emit, self.approve), 15)
        self.assertLess(len(repr(self.events).encode()), 1_000_000)
        self.assertNotIn("never render", repr(self.events))
        self.assertNotIn("ignore", repr(self.events))
        self.assertEqual(sum(e["type"] == "tool_end" for e in self.events), 40)
        self.assertEqual(self.events[-1], {"type": "text", "delta": "answer"})
        self.assertIn("[Preview truncated]", repr(self.events))

    async def test_gemini_stream(self):
        command = self.script("""
import json
for e in [
 dict(type='init',session_id='s'),
 dict(type='message',role='assistant',content='hello',delta=True),
 dict(type='tool_use',tool_id='t',tool_name='read',parameters={}),
 dict(type='tool_result',tool_id='t',status='success',output='ok'),
 dict(type='result',status='success')]:
 print(json.dumps(e),flush=True)
""")
        backend = cli.create(self.context("gemini", command))
        await asyncio.wait_for(backend.run("test", self.emit, self.approve), 5)
        self.assertEqual(
            [e["type"] for e in self.events],
            ["session", "text", "tool_start", "tool_end"],
        )
        self.assertIsNone(backend.proc)

    @unittest.skipUnless(shutil.which("node"), "Node required")
    async def test_sdk_bridge_contract(self):
        bridge = self.root / "fake.mjs"
        bridge.write_text("""
import readline from 'node:readline';
const rl=readline.createInterface({input:process.stdin});
const send=o=>console.log(JSON.stringify(o));
rl.on('line', line=>{
 const m=JSON.parse(line);
 if(m.type==='start') {
  send({type:'session',id:'s'});
  send({type:'approval',id:'a',command:'test',reason:'read'});
 } else if(m.type==='decision') {
  send({type:'text',delta:String(m.allow)});
  send({type:'done',ok:true});
 }
});
""")
        with patch.object(cli, "SDK", bridge):
            backend = cli.create(self.context("claude", "/unused"))
            await asyncio.wait_for(backend.run("test", self.emit, self.approve), 5)
        self.assertIn({"type": "text", "delta": "false"}, self.events)
        self.assertIsNone(backend.proc)

    async def test_cancel(self):
        command = self.script("import time\ntime.sleep(60)\n")
        backend = cli.create(self.context("pi", command))
        task = asyncio.create_task(backend.run("test", self.emit, self.approve))
        await asyncio.sleep(0.1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(backend.proc)

    async def test_failure(self):
        command = self.script("import sys\nsys.exit(2)\n")
        backend = cli.create(self.context("gemini", command))
        with self.assertRaises(RuntimeError):
            await backend.run("test", self.emit, self.approve)
        self.assertIsNone(backend.proc)


if __name__ == "__main__":
    unittest.main()
