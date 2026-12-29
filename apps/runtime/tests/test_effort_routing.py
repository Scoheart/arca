"""Offline contracts for native reasoning controls."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from agw.backend import Context
from agw.cli_backends import Antigravity, Pi, SDKBackend
from agw.messages import Grok
from agw.native import Kilo, OpenCode


def context(kind, effort=None):
    return Context(
        kind,
        Path("/tmp"),
        Path("/tmp"),
        "/synthetic/cli",
        {"PATH": os.environ.get("PATH", os.defpath)},
        model="provider/model",
        options={} if effort is None else {"_effort": effort},
    )


async def emit(_):
    pass


class EffortRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_launch_arguments(self):
        for cls, kind, flag, cases in (
            (Pi, "pi", "--thinking", [(None, None), ("none", "off"), ("high", "high")]),
            (
                Antigravity,
                "antigravity",
                "--effort",
                [(None, None), ("none", "none"), ("max", "max")],
            ),
        ):
            for level, expected in cases:
                with self.subTest(kind=kind, level=level):
                    backend = cls(context(kind, level))
                    with patch.object(
                        backend,
                        "start",
                        AsyncMock(side_effect=RuntimeError("captured")),
                    ) as start:
                        with self.assertRaisesRegex(RuntimeError, "captured"):
                            await backend.run("synthetic", emit, emit)
                    args = start.await_args.args[0]
                    if expected is None:
                        self.assertNotIn(flag, args)
                    else:
                        self.assertEqual(args[args.index(flag) + 1], expected)
                    self.assertIn("--model", args)

    def test_grok_arguments(self):
        for level in (None, "none", "minimal", "high", "max"):
            args = Grok(context("grok", level)).arguments()
            if level is None:
                self.assertNotIn("--reasoning-effort", args)
            else:
                self.assertEqual(args[args.index("--reasoning-effort") + 1], level)
            self.assertIn("dontAsk", args)

    async def test_opencode_variant_per_turn(self):
        class Stream:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            @property
            def content(self):
                async def events():
                    yield b'data: {"type":"session.idle","properties":{"sessionID":"synthetic"}}'

                return events()

        class Http:
            def get(self, *args, **kwargs):
                return Stream()

        for cls, kind in ((OpenCode, "opencode"), (Kilo, "kilo")):
            backend = cls(context(kind))
            backend.http = Http()
            backend.base = "http://127.0.0.1"
            requests = []

            async def request(method, path, **kwargs):
                if path.endswith("/prompt_async"):
                    requests.append(kwargs["json"])
                if path == "/session":
                    return {"id": "synthetic"}
                return {"directory": "/tmp"}

            with (
                patch.object(backend, "start", AsyncMock()),
                patch.object(backend, "request", request),
            ):
                for level in (None, "low", "high", None):
                    if level is None:
                        backend.ctx.options.pop("_effort", None)
                    else:
                        backend.ctx.options["_effort"] = level
                    await backend.run("synthetic", emit, emit)
            self.assertEqual(
                [r.get("variant") for r in requests], [None, "low", "high", None]
            )
            self.assertTrue(
                all(
                    r["model"] == {"providerID": "provider", "modelID": "model"}
                    for r in requests
                )
            )

    async def test_sdk_start_payload(self):
        async def records():
            yield {"type": "done", "ok": True}

        for kind in ("claude", "copilot"):
            for level in (None, "high"):
                backend = SDKBackend(context(kind, level))
                with (
                    patch("shutil.which", return_value="/synthetic/node"),
                    patch.object(backend, "start", AsyncMock()),
                    patch.object(backend, "send", AsyncMock()) as send,
                    patch.object(backend, "records", records),
                ):
                    await backend.run("synthetic", emit, emit)
                payload = send.await_args.args[0]
                self.assertEqual(payload.get("effort"), level)
                self.assertEqual("effort" in payload, level is not None)


SDK = Path(__file__).resolve().parents[1] / "sdk"


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class SDKContractTests(unittest.TestCase):
    def run_node(self, args, home):
        cmd = [shutil.which("node"), *args]
        if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
            cmd = [
                "/usr/bin/sandbox-exec",
                "-p",
                "(version 1)(allow default)(deny network*)",
                *cmd,
            ]
        result = subprocess.run(
            cmd,
            cwd=home,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "HOME": home,
                "TMPDIR": home,
            },
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-1000:])
        return result.stdout

    def test_copilot_create_and_resume(self):
        script = """
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
const {runCopilot} = await import(pathToFileURL(process.argv[1]));
let options;
class Client {
  async createSession(o) { options=o; return this.session(); }
  async resumeSession(id,o) { options=o; return this.session(); }
  session() { return {sessionId:'s',on:()=>()=>{},sendAndWait:async()=>({}),disconnect:async()=>{}}; }
  async stop() {}
}
for (const session of [undefined, 's']) for (const effort of [undefined, 'low', 'max', 'none']) {
  await runCopilot({cwd:'/tmp',model:'m',session,effort}, {CopilotClient:Client},
    {emit:()=>{},nextPrompt:async()=>'synthetic',hasPrompt:()=>false}, {COPILOT_ACCESS_TOKEN:'synthetic'});
  assert.equal(options.reasoningEffort, ['low','max'].includes(effort) ? effort : undefined);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            self.run_node(
                ["--input-type=module", "-e", script, str(SDK / "copilot.mjs")], tmp
            )

    def test_claude_bridge_effort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(SDK / "bridge.mjs", root)
            shutil.copy(SDK / "qoder-transport.mjs", root)
            pkg = root / "node_modules/@anthropic-ai/claude-agent-sdk"
            pkg.mkdir(parents=True)
            (pkg / "package.json").write_text(
                '{"type":"module","exports":"./index.mjs"}'
            )
            (pkg / "index.mjs").write_text("""
import {writeFileSync} from 'node:fs';
export function query({options}) {
  writeFileSync(process.env.HOME + '/options.json', JSON.stringify(options));
  return (async function*(){ yield {type:'result',subtype:'success'}; })();
}
""")
            for effort in (None, "high", "max", "none"):
                command = [shutil.which("node"), str(root / "bridge.mjs")]
                if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
                    command = [
                        "/usr/bin/sandbox-exec",
                        "-p",
                        "(version 1)(allow default)(deny network*)",
                        *command,
                    ]
                proc = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=tmp,
                    env={
                        "PATH": os.environ.get("PATH", os.defpath),
                        "HOME": tmp,
                        "TMPDIR": tmp,
                    },
                    text=True,
                )
                try:
                    frame = {
                        "type": "start",
                        "agent": "claude",
                        "cwd": tmp,
                        "command": "/synthetic/claude",
                        "prompt": "synthetic",
                    }
                    if effort is not None:
                        frame["effort"] = effort
                    out, err = proc.communicate(json.dumps(frame) + "\n", timeout=10)
                    self.assertIn('"ok":true', out, err)
                    opts = json.loads((root / "options.json").read_text())
                    self.assertEqual(
                        opts.get("effort"),
                        effort if effort in ("high", "max") else None,
                    )
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
