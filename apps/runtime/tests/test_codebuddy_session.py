"""Exercise the two input contracts of the bundled CodeBuddy SDK."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class CodeBuddySession(unittest.TestCase):
    def test_bridge_does_not_wait_for_end_of_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = Path(__file__).resolve().parents[1] / "sdk"
            for file in ("bridge.mjs", "qoder-transport.mjs"):
                shutil.copy(sdk / file, root)
            module = root / "node_modules/@tencent-ai/agent-sdk"
            module.mkdir(parents=True)
            (module / "package.json").write_text(
                '{"type":"module","exports":"./index.mjs"}'
            )
            (module / "index.mjs").write_text("""
export async function* query({prompt}) {
  // query() drains its input before reading the first response.
  for await (const item of prompt) {}
  throw Error('unexpected end');
}
export function unstable_v2_createSession(options) {
  if(options.permissionMode !== 'default' || !options.canUseTool) throw Error();
  let text;
  return { async send(value) { text=value; }, close(){}, async *stream() {
    yield {type:'assistant',session_id:'test',message:{content:[{type:'text',text}]}};
    yield {type:'result',subtype:'success'};
  }};
}
export function unstable_v2_resumeSession(id, options) {
  if(id!=='test') throw Error();
  return unstable_v2_createSession(options);
}
""")
            for session in (None, "test"):
                with subprocess.Popen(
                    ["node", str(root / "bridge.mjs")],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    cwd=root,
                ) as proc:
                    try:
                        proc.stdin.write(
                            json.dumps(
                                {
                                    "type": "start",
                                    "agent": "codebuddy",
                                    "prompt": "hello",
                                    "session": session,
                                }
                            )
                            + "\n"
                        )
                        proc.stdin.flush()
                        proc.wait(timeout=3)
                        events = [json.loads(line) for line in proc.stdout]
                        self.assertEqual(events[-1], {"type": "done", "ok": True})
                        self.assertIn({"type": "text", "delta": "hello"}, events)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
