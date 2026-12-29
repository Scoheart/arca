"""LaunchAgent scheduling migration, using synthetic plists only."""

import asyncio
import contextlib
import io
import os
from pathlib import Path
import plistlib
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import __main__ as cli


class LaunchPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-launch-policy-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / "checkout"
        self.base.mkdir()
        self.directory = self.root / "LaunchAgents"
        self.directory.mkdir(mode=0o700)
        self.plist = self.directory / (cli.LABEL + ".plist")
        self.data = {
            "Label": cli.LABEL,
            "WorkingDirectory": str(self.base),
            "ProgramArguments": [str(self.base / "agrctl"), "serve"],
            "ProcessType": "Background",
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ExitTimeOut": 25,
            "Umask": 0o077,
            "EnvironmentVariables": {"SYNTHETIC": "preserve"},
            "OtherField": ["preserve", 1],
        }

    def write(self, data=None, fmt=plistlib.FMT_XML):
        self.plist.write_bytes(plistlib.dumps(data or self.data, fmt=fmt))
        self.plist.chmod(0o600)

    def upgrade(self):
        return cli.upgrade_scheduling(self.plist, self.base)

    def test_migrates_only_background_and_is_idempotent(self):
        for fmt in (plistlib.FMT_XML, plistlib.FMT_BINARY):
            with self.subTest(fmt=fmt):
                self.write(fmt=fmt)
                self.assertTrue(self.upgrade())
                raw = self.plist.read_bytes()
                self.assertEqual(
                    raw.startswith(b"bplist00"), fmt == plistlib.FMT_BINARY
                )
                expected = dict(self.data)
                del expected["ProcessType"]
                self.assertEqual(plistlib.loads(raw), expected)
                self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o600)
                self.assertFalse(self.upgrade())
                self.assertEqual(self.plist.read_bytes(), raw)
                self.assertEqual(list(self.directory.iterdir()), [self.plist])

    def test_rejects_unrelated_and_custom_policies(self):
        for field, value in (
            ("Label", "other"),
            ("WorkingDirectory", "/other"),
            ("ProgramArguments", ["/other", "serve"]),
            ("Program", "/other"),
            ("ProcessType", "Interactive"),
            ("ProcessType", "Standard"),
            ("ProcessType", None),
        ):
            with self.subTest(field=field, value=value):
                data = dict(self.data)
                if value is None:
                    data[field] = 1
                else:
                    data[field] = value
                self.write(data)
                original = self.plist.read_bytes()
                with self.assertRaises(RuntimeError):
                    self.upgrade()
                self.assertEqual(self.plist.read_bytes(), original)

    def test_rejects_symlinks_hardlinks_and_unsafe_permissions(self):
        self.write()
        actual = self.directory / "actual"
        self.plist.rename(actual)
        self.plist.symlink_to(actual)
        with self.assertRaises(OSError):
            self.upgrade()
        self.plist.unlink()
        os.link(actual, self.plist)
        with self.assertRaises(RuntimeError):
            self.upgrade()
        self.plist.unlink()
        actual.rename(self.plist)
        self.plist.chmod(0o666)
        with self.assertRaises(RuntimeError):
            self.upgrade()
        self.plist.chmod(0o600)
        with patch.object(cli.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(RuntimeError):
                self.upgrade()

    def test_invalid_and_failed_write_leave_original(self):
        self.plist.write_bytes(b"invalid")
        self.plist.chmod(0o600)
        with self.assertRaises(RuntimeError):
            self.upgrade()
        self.write()
        original = self.plist.read_bytes()
        with patch.object(cli.os, "replace", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                self.upgrade()
        self.assertEqual(self.plist.read_bytes(), original)
        self.assertEqual(list(self.directory.iterdir()), [self.plist])

    def test_concurrent_edit_is_preserved(self):
        self.write()
        new_data = dict(self.data, OtherField=["concurrent"])
        fsync = os.fsync

        def concurrent_edit(fd):
            self.plist.write_bytes(plistlib.dumps(new_data))
            fsync(fd)

        with patch.object(cli.os, "fsync", side_effect=concurrent_edit):
            with self.assertRaisesRegex(RuntimeError, "changed"):
                self.upgrade()
        self.assertEqual(plistlib.loads(self.plist.read_bytes()), new_data)
        self.assertEqual(list(self.directory.iterdir()), [self.plist])

    def test_install_uses_default_policy_without_loading_real_service(self):
        home = self.root / "home"
        home.mkdir()
        binary = self.root / "transport"
        binary.touch()
        with (
            patch.object(cli, "BASE", self.base),
            patch.object(cli, "PLIST", self.plist),
            patch.object(cli, "BINARY", binary),
            patch.object(cli, "init"),
            patch.object(cli, "Config"),
            patch.object(cli, "binary_path", return_value=None),
            patch.object(cli.Path, "home", return_value=home),
            patch.object(cli.sys, "platform", "darwin"),
            patch.dict(os.environ, {}, clear=True),
            patch.object(cli, "installed", return_value=False),
            patch.object(cli, "load") as load,
        ):
            cli.install()
        load.assert_called_once_with()
        data = plistlib.loads(self.plist.read_bytes())
        self.assertNotIn("ProcessType", data)
        self.assertEqual(data["RunAtLoad"], True)
        self.assertEqual(data["KeepAlive"], True)
        self.assertEqual(data["ThrottleInterval"], 10)
        self.assertEqual(data["Umask"], 0o077)
        self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o600)

    def test_command_reports_without_loading_service(self):
        output = io.StringIO()
        with (
            patch.object(cli.sys, "platform", "darwin"),
            patch.dict(os.environ, {}, clear=True),
            patch.object(cli, "upgrade_scheduling", return_value=True),
            patch.object(cli, "load") as load,
            patch.object(cli, "unload") as unload,
            contextlib.redirect_stdout(output),
        ):
            asyncio.run(
                cli.cli(SimpleNamespace(command="upgrade-scheduling", json=True))
            )
        self.assertEqual(
            output.getvalue().strip(), '{"changed": true, "restartRequired": true}'
        )
        load.assert_not_called()
        unload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
