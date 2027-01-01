"""Exercise the same environment selection used by the macOS host, in a fake home."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend


@unittest.skipUnless(sys.platform == "darwin", "macOS environment modes")
class ExecutionEnvironmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.user = self.base / "user"
        self.gateway = self.user / ".agent-gateway"
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.user),
            "PATH": "/usr/bin:/bin", "PRIVATE_API_KEY": "not-inherited"}, clear=True))
        for module in (config, engine):
            self.enterContext(patch.object(module, "HOME", self.gateway))
        self.profile = config.Profile("pi", "pi", "Pi", "/bin/sh", self.root, ("",), {})
        self.host = engine.Host(SimpleNamespace(), self.profile, "local", {}, factory=Backend)
        self.addAsyncCleanup(self.host.close)
        self.meta = dict(id="one", cwd=str(self.root), model=self.profile.default)
        self.path = self.gateway / "environments/pi.json"
        self.path.parent.mkdir(mode=0o700)
        for name in ("grok", "claude"):
            binary = self.user / f".{name}/bin/{name}"
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh\nprintf "%s" "$HOME"\n')
            binary.chmod(0o700)
            link = self.user / ".local/bin" / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(binary)

    def save(self, mode, tools=None):
        self.path.write_text(json.dumps({"mode": mode, "tools": tools or []}))
        self.path.chmod(0o600)

    async def current(self):
        return await self.host.engine(self.meta, None, self.profile)

    async def shell(self, worker, script):
        p = await worker.ctx.launch(["/bin/sh", "-c", script], stderr=True)
        out, err = await p.communicate()
        self.assertEqual(p.returncode, 0, err)
        return out.decode()

    async def test_native_default_keeps_sandbox_and_private_gateway(self):
        worker = await self.current()
        self.assertEqual(worker.ctx.env["HOME"], str(self.user))
        self.assertNotIn("PRIVATE_API_KEY", worker.ctx.env)
        self.assertEqual(await self.shell(worker, "grok"), str(self.user))
        private = self.user / ".ssh/id_rsa"
        private.parent.mkdir()
        private.write_text("fixture")
        self.save("native")
        await self.shell(worker, f'! cat "{private}" && ! cat "{self.path}" && ! touch blocked')

    async def test_selective_and_isolated_relaunch_only_changed_worker(self):
        self.save("shared", ["grok"])
        shared = await self.current()
        self.assertEqual(shared.ctx.env["HOME"], str(self.gateway / "workers/pi"))
        self.assertIs(shared, await self.current())
        self.assertEqual(await self.shell(shared, "grok"), str(self.user))
        await self.shell(shared, f'! cat "{self.user}/.claude/bin/claude"')
        self.save("isolated")
        isolated = await self.current()
        self.assertIsNot(shared, isolated)
        self.assertNotIn(str(self.user / ".local/bin"), isolated.ctx.env["PATH"])
        await self.shell(isolated, f'! cat "{self.user}/.grok/bin/grok"')
        self.save("native")
        self.assertEqual((await self.current()).ctx.env["HOME"], str(self.user))

    async def test_other_profiles_and_invalid_settings(self):
        self.path.with_name("other.json").write_text('{"mode":"isolated","tools":[]}')
        self.assertEqual((await self.current()).ctx.env["HOME"], str(self.user))
        for mode, tools in [("unknown", []), ("shared", ["../.ssh"]), ("native", ["grok"])]:
            self.save(mode, tools)
            with self.assertRaises(ValueError):
                await self.current()
        self.path.unlink()
        self.path.symlink_to(self.path.with_name("other.json"))
        with self.assertRaises(ValueError):
            await self.current()

    async def test_profile_binaries_and_settings_stay_read_only(self):
        config_path = self.user / ".grok/config.toml"
        config_path.write_text("fixture")
        for mode, tools in [("native", []), ("shared", ["grok"])]:
            self.save(mode, tools)
            worker = await self.current()
            await self.shell(worker, f'! touch "{self.user}/.grok/bin/new" && ! touch "{config_path}"')
            self.assertEqual(await self.shell(worker, f'cat "{config_path}"'), "fixture")

    async def test_home_change_does_not_expose_worker_provider_or_change_pi_model_dir(self):
        engine = await self.current()
        self.assertEqual(engine.ctx.env["PI_CODING_AGENT_DIR"],
                         str(self.gateway / "workers/pi/.pi/agent"))
        secret = self.gateway / "providers/other.json"
        secret.parent.mkdir()
        secret.write_text("private")
        await self.shell(engine, f'! cat "{secret}"')

    async def test_missing_shared_binary_does_not_fall_back_to_another_profile(self):
        self.save("shared", ["grok"])
        (self.user / ".local/bin/grok").unlink()
        other = self.user / ".local/bin/other"
        other.write_text("#!/bin/sh\nexit 0\n")
        other.chmod(0o700)
        await self.shell(await self.current(), f'! cat "{other}"')
