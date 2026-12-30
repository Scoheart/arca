import json
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
import manage


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.source = self.home / "source"
        self.source.mkdir()
        (self.source / "managed-v2").write_text("2\n")
        (self.source / "desktop-version").write_text("5.12.0")
        self.calls = []
        self.owner = manage.Manager(self.home, self.source, self.run_command, inspect_job=lambda: None)
        self.current = self.owner.current

    def run_command(self, *args):
        self.calls.append(args[-1])
        if args[-1] == "install":
            self.owner.plist.parent.mkdir(parents=True, exist_ok=True)
            self.owner.plist.write_bytes(plistlib.dumps(dict(Label=manage.LABEL,
                ProgramArguments=[str(self.current / "agrctl"), "serve"], WorkingDirectory=str(self.current))))
            if (self.current / "fail").exists():
                raise RuntimeError("start failed")

    def test_first_install_update_repair_uninstall(self):
        m = self.owner
        m.apply("install")
        self.assertIn("install", self.calls)
        (self.current / "desktop-version").write_text("5.11.0")
        m.apply("upgrade")
        self.assertEqual((self.current / "desktop-version").read_text(),"5.12.0")
        (self.current / "broken").touch()
        m.apply("repair")
        self.assertFalse((self.current / "broken").exists())
        data = self.home / ".agent-gateway/config.toml"
        data.parent.mkdir(exist_ok=True)
        data.write_text("preserved")
        m.apply("uninstall")
        self.assertFalse(self.current.exists())
        self.assertTrue(m.optout.exists())
        self.assertEqual(data.read_text(),"preserved")
        m.apply("install")
        self.assertFalse(m.optout.exists())

    def test_binding_migration_and_rollback(self):
        m = self.owner
        m.apply("install")
        path = m.socket.parent / "runtime-binding.json"
        path.parent.mkdir(mode=0o700)
        before = dict(endpoint="https://gateway.example/api/agent-gateway", deviceId="d",
                      token="synthetic", accountScope="scope", allowedAgents=["pi"])
        path.write_text(json.dumps(before))
        path.chmod(0o600)
        (self.source / "fail").touch()
        with self.assertRaises(RuntimeError):
            m.apply("upgrade")
        self.assertEqual(json.loads(path.read_bytes()), before)
        (self.source / "fail").unlink()
        m.apply("upgrade")
        self.assertEqual(json.loads(path.read_bytes()), dict(before, endpoint="https://gateway.example/api/agent/v1"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        inode = path.stat().st_ino
        m.apply("repair")
        self.assertEqual(path.stat().st_ino, inode)

    def test_binding_refuses_unsafe_files(self):
        m = self.owner
        m.apply("install")
        path = m.socket.parent / "runtime-binding.json"
        path.parent.mkdir(mode=0o700)
        path.symlink_to(self.source / "desktop-version")
        with self.assertRaises(ValueError):
            m.apply("upgrade")
        self.assertTrue(path.is_symlink())

    def test_refuse_downgrade_even_during_repair(self):
        self.owner.apply("install")
        (self.current / "desktop-version").write_text("5.13.0")
        for action in ("upgrade", "repair"):
            with self.assertRaises(ValueError):
                self.owner.apply(action)

    def test_failed_upgrade_restores_old_install(self):
        self.owner.apply("install")
        (self.current / "desktop-version").write_text("5.10.0")
        (self.source / "fail").touch()
        with self.assertRaises(RuntimeError):
            self.owner.apply("upgrade")
        self.assertEqual((self.current / "desktop-version").read_text(),"5.10.0")
        self.assertFalse((self.current.parent / "previous").exists())

    def test_unowned_and_busy_services_untouched(self):
        m = self.owner
        m.apply("install")
        self.calls.clear()
        m.plist.write_bytes(plistlib.dumps(dict(WorkingDirectory="/other")))
        with self.assertRaises(ValueError):
            m.apply("repair")
        self.assertFalse(self.calls)
        m.plist.unlink()
        m.socket.parent.mkdir(exist_ok=True)
        m.socket.touch()
        with self.assertRaises(RuntimeError):
            m.apply("uninstall")
        self.assertTrue(self.current.exists())

    def test_external_link_blocks_install(self):
        m=self.owner
        m.link.parent.mkdir(parents=True)
        m.link.symlink_to("/other/agrctl")
        with self.assertRaises(ValueError):
            m.apply("install")
        self.assertFalse(self.current.exists())

class PackageContract(unittest.TestCase):
    def test_idle_gate(self):
        status={"concurrency":{"active":0}}
        runtime=dict(pendingApprovals=0,pendingEvents=0,pendingReceipts=0,cloudActive={"host":0})
        self.assertTrue(manage.idle(status,runtime,[]))
        for k in ["pendingApprovals","pendingEvents","pendingReceipts"]:
            self.assertFalse(manage.idle(status,{**runtime,k:1},[]))
        self.assertFalse(manage.idle(status,{**runtime,"cloudActive":{"host":1}},[]))
        self.assertFalse(manage.idle(status,runtime,[{}]))

    def test_release_and_verifier_require_payload(self):
        repo=Path(__file__).resolve().parents[3]
        for f in ["scripts/release-local.sh",".github/scripts/verify-stable-release.sh"]:
            self.assertIn("Runtime.tar.gz",(repo/f).read_text())

class Ownership(unittest.TestCase):
    def test_registered_external_label_is_never_stopped(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            calls = []
            manager = manage.Manager(home, home, lambda *args: calls.append(args),
                                     inspect_job=lambda: "program = /other/agrctl\npid = 9")
            with self.assertRaises(manage.Busy):
                manager.drain()
            self.assertEqual(calls, [])

    def test_runtime_maintenance_holds_new_work_before_bootout(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            requests = []
            jobs = []
            def run(*args):
                requests.append(args[1])
                jobs.clear()
                manager.socket.unlink()
            manager = manage.Manager(home, home, run, inspect_job=lambda: next(iter(jobs), None))
            jobs.append(f"program = {manager.current}/agrctl\npid = 11")
            manager.plist.parent.mkdir(parents=True)
            manager.plist.touch()
            manager.socket.parent.mkdir(mode=0o700)
            manager.socket.touch(mode=0o600)
            replies = {"status":{"pid":11,"concurrency":{"active":0}}, "approvals":[],
                       "runtime-status":dict(cloudActive={}, pendingApprovals=0,pendingEvents=1,pendingReceipts=0),
                       "prepare-stop":{"ready":True,"pid":11}}
            def query(_, op):
                requests.append(op)
                return replies[op]
            with patch.object(manage, "query", query):
                with self.assertRaises(manage.Busy):
                    manager.drain()
                self.assertNotIn("prepare-stop",requests)
                replies["runtime-status"]["pendingEvents"] = 0
                self.assertTrue(manager.drain())
                self.assertEqual(requests[-2:], ["prepare-stop","bootout"])
