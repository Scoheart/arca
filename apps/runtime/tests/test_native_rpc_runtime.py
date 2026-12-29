"""Installed native CLI version probes through the real worker launch path.

These tests validate command resolution, Profile.context isolation and
Context.launch only. They do not authenticate or start a model conversation.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw import config


KINDS = (
    "cursor",
    "amp",
    "auggie",
    "codex",
    "dsh",
    "cline",
    "zcode",
    "minimax",
    "junie",
    "goose",
    "vibe",
    "kiro",
    "devin",
)


@unittest.skipUnless(
    sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists(),
    "Runtime probe requires macOS sandbox-exec",
)
class NativeRuntimeProbe(unittest.IsolatedAsyncioTestCase):
    async def probe(self, kind: str) -> None:
        installed_home = Path.home()
        with tempfile.TemporaryDirectory(prefix=f"agw-runtime-{kind}-") as td:
            base = Path(td).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            gateway_home = base / "gateway"
            env = {"HOME": str(base / "empty-home"), "PATH": os.environ.get("PATH", "")}

            # Resolve only the installed command while preventing the profile
            # from seeing the user's HOME, credentials, or proxy environment.
            # Path.home is used only to locate allowlisted installed runtime
            # code (for example Junie's selected binary); the process itself
            # receives only its private thread HOME below.
            with patch.object(Path, "home", return_value=installed_home), patch.dict(
                os.environ, env, clear=True
            ), patch.object(config, "HOME", gateway_home):
                command = config.resolve_command(kind, {})
                if not command:
                    self.skipTest(f"{kind}: executable is not installed")
                profile = config.Profile(
                    key=f"probe-{kind}",
                    kind=kind,
                    label=kind,
                    command=command,
                    root=workspace,
                    models=("",),
                    options={},
                )
                state = gateway_home / "workers" / profile.key / "threads" / "probe"
                state.mkdir(parents=True, mode=0o700)
                context = profile.context(
                    {"cwd": str(workspace), "model": ""}, state, None
                )

                # The production sandbox already blocks worker access to
                # provider paths. Add a blanket network deny for this probe.
                policy = list(context.prefix)
                self.assertEqual(policy[0], "/usr/bin/sandbox-exec")
                policy[-1] += "\n(deny network*)"
                context.prefix = tuple(policy)
                self.assertEqual(context.env["HOME"], str(state / "home"))
                self.assertFalse(any(name.endswith(("API_KEY", "AUTH_TOKEN", "ACCESS_TOKEN")) for name in context.env))

                command = [context.command]
                if Path(context.command).suffix in {".cjs", ".mjs"}:
                    node = shutil.which("node", path=context.env["PATH"])
                    self.assertTrue(node, f"{kind}: Node.js runtime unavailable")
                    command = [node, context.command]
                proc = await context.launch(
                    [*command, "--version"],
                    stdin=False,
                    stdout=True,
                    stderr=True,
                    limit=256 * 1024,
                )
                try:
                    stdout, stderr = await asyncio.wait_for(proc.communicate(), 15)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, 9)
                    await proc.wait()
                    self.fail(f"{kind}: --version timed out in the network-denied worker")

                out = (stdout + b"\n" + stderr).decode("utf-8", "replace")[:1000]
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"{kind}: Context.launch --version failed ({proc.returncode}): {out}",
                )
                self.assertTrue(out.strip(), f"{kind}: --version produced no output")


def _runtime_test(kind: str):
    async def test(self):
        await self.probe(kind)

    test.__name__ = f"test_profile_context_launch_{kind}"
    test.__doc__ = f"Probe installed {kind} version through Profile.context and Context.launch."
    return test


for _kind in KINDS:
    setattr(NativeRuntimeProbe, f"test_profile_context_launch_{_kind}", _runtime_test(_kind))


if __name__ == "__main__":
    unittest.main()
