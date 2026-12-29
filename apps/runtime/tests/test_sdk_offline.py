"""Native SDK initialization only. No prompt, login, or network access."""

import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw import config

BASE = Path(__file__).resolve().parents[1]
SDK = BASE / "sdk"
NODE_MODULES = SDK / "node_modules"
QODER = NODE_MODULES / "@qoder-ai/qoder-agent-sdk/dist/index.js"
CODEBUDDY = NODE_MODULES / "@tencent-ai/agent-sdk/lib/index.js"
CODEBUDDY_CLI = NODE_MODULES / "@tencent-ai/agent-sdk/cli/dist/codebuddy-headless.js"


@unittest.skipUnless(
    sys.platform == "darwin"
    and Path("/usr/bin/sandbox-exec").exists()
    and QODER.exists()
    and CODEBUDDY.exists()
    and shutil.which("node"),
    "Requires macOS sandbox and installed SDKs",
)
class OfflineSDKTests(unittest.IsolatedAsyncioTestCase):
    async def probe(self, agent):
        with tempfile.TemporaryDirectory(prefix="agw-sdk-") as temp:
            home = Path(temp).resolve()
            root = home / "project"
            root.mkdir()
            state = home / "state"
            state.mkdir()
            node = shutil.which("node")
            with patch.object(config, "HOME", home / "gateway"):
                profile = config.Profile(agent, agent, agent, node, root, ("",), {})
                ctx = profile.context(
                    {"cwd": str(root), "model": agent + "/default"}, state, None
                )
            # Deny all networking, including loopback. No user home is allowed.
            prefix = list(ctx.prefix)
            prefix[-1] += "\n(deny network*)"
            common = """
const write = o => process.stdout.write(JSON.stringify(o)+'\\n');
console.log = console.info = console.warn = console.error = () => {};
"""
            if agent == "qoder":
                transport = root / "qoder-transport.mjs"
                source = (
                    (SDK / "qoder-transport.mjs")
                    .read_text()
                    .replace(
                        "stdio: ['pipe', 'pipe', 'ignore']",
                        "stdio: ['pipe', 'pipe', 'pipe']",
                    )
                )
                source = source.replace(
                    "'./node_modules/@qoder-ai/qodercli/bundle/qodercli.js'",
                    json.dumps(
                        (
                            NODE_MODULES / "@qoder-ai/qodercli/bundle/qodercli.js"
                        ).as_uri()
                    ),
                )
                source = source.replace(
                    "this.child.stdin.on('error', () => {});",
                    "this.child.stderr.on('data', b => { globalThis.__qoderDiagnostic = "
                    "((globalThis.__qoderDiagnostic || '') + b.toString()).slice(-300); }); "
                    "this.child.stdin.on('error', () => {});",
                )
                transport.write_text(source)
                source = (
                    common
                    + f"""
const {{query, accessToken}} = await import({json.dumps(QODER.as_uri())});
const {{qoderTransport}} = await import({json.dumps(transport.as_uri())});
async function* noPrompt() {{ await new Promise(() => {{}}); }}
let q;
try {{
 const auth = accessToken('synthetic-only');
 q = query({{prompt:noPrompt(),options:{{cwd:process.cwd(),permissionMode:'default',auth:accessToken('synthetic-only'),
 settingSources:[],transport:qoderTransport({{cwd:process.cwd()}}, auth)}}}});
 await q.initializationResult();
 write({{ok:true}});
}} catch (e) {{ write({{ok:false, error:e.name,
 authRequired:globalThis.__qoderDiagnostic?.includes('Not logged in') === true}}); }}
finally {{ try {{ await q?.close(); }} catch {{}} }}
"""
                )
            else:
                source = (
                    common
                    + f"""
const {{query}} = await import({json.dumps(CODEBUDDY.as_uri())});
let q;
try {{
 q = query({{options:{{cwd:process.cwd(),permissionMode:'default',
 settingSources:[],pathToCodebuddyCode:{json.dumps(str(CODEBUDDY_CLI))}}}}});
 await q.connect();
 write({{ok:true}});
}} catch (e) {{ write({{ok:false,error:e.name}}); }}
finally {{ try {{ await q?.return?.(); }} catch {{}} }}
"""
                )
            proc = await asyncio.create_subprocess_exec(
                *prefix,
                node,
                "--input-type=module",
                "-e",
                source,
                cwd=root,
                env=ctx.env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                async with asyncio.timeout(60):
                    raw = await proc.stdout.readline()
                    result = (
                        json.loads(raw) if raw else {"ok": False, "error": "early exit"}
                    )
                    if agent == "qoder" and result.get("authRequired"):
                        self.skipTest(
                            "Qoder CLI rejected synthetic authentication with network denied"
                        )
                    self.assertTrue(result["ok"], f"{agent} initialization: {result}")
            finally:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGTERM)
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)

    async def test_qoder_initialization(self):
        await self.probe("qoder")

    async def test_codebuddy_initialization(self):
        await self.probe("codebuddy")
