"""Locally scoped Pi project writes retain worker isolation."""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw import config
from agw.locations import Locations


class PiWriteRootTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.profile = config.Profile("pi", "pi", "Pi", "/bin/sh", self.root, ("",), {})

    def test_default_deny_and_exact_scope(self):
        p = self.profile
        self.assertTrue(config.project_read_only(p))
        p.options["pi_write_root"] = str(self.root)
        with patch.object(sys, "platform", "darwin"):
            loc = Locations(p, self.base / "scratch")
            self.assertFalse(loc.project.read_only)
            self.assertIsNotNone(loc.scratch)
            self.assertTrue(config.project_read_only(replace(p, root=loc.scratch.root)))
            self.assertTrue(config.project_read_only(replace(p, kind="gemini")))
            self.assertTrue(config.project_read_only(replace(p, root=self.root.parent)))
            loc.request("fs/createDirectory", {"path": str(self.root / "src")})
            self.assertTrue((self.root / "src").is_dir())
        with patch.object(sys, "platform", "linux"):
            self.assertTrue(config.project_read_only(p))

    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox")
    def test_worker_writes_code_but_not_private_files_or_gateway(self):
        p = self.profile
        home = self.base / "worker"
        home.mkdir()
        gateway = self.root / "apps" / "runtime"
        gateway.mkdir(parents=True)
        for sub in (".git", ".pi", "private", "agent-memory"):
            (self.root / sub).mkdir()
        def can_write(path):
            with patch.object(config, "BASE", gateway):
                prefix = config.sandbox(p, home, home, None)
            r = subprocess.run([*prefix, "/bin/sh", "-c", 'printf 1 > "$1"', "probe", str(path)],
                               cwd=self.root, capture_output=True)
            self.assertEqual(path.exists(), r.returncode == 0)
            return r.returncode == 0
        self.assertFalse(can_write(self.root / "main.py"))
        p.options["pi_write_root"] = str(self.root)
        self.assertTrue(can_write(self.root / "main.py"))
        for file in (".git/config", ".pi/settings.json", "private/item", "agent-memory/note",
                     ".env.local", "auth.json", "apps/runtime/main.py", "../outside"):
            with self.subTest(file=file):
                self.assertFalse(can_write(self.root / file))
        (self.root / "alias").symlink_to(self.base, target_is_directory=True)
        self.assertFalse(can_write(self.root / "alias" / "outside"))
