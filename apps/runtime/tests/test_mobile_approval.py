"""Phone permissions are local to an explicitly configured Linux Freehand host."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend


class CommandProbe(Backend):
    async def run(self, prompt, emit, approve):
        allowed = await approve({"command": prompt})
        await emit({"type": "text", "delta": "allowed" if allowed else "denied"})


@unittest.skipUnless(sys.platform == "linux", "Linux Freehand only")
class MobileApproval(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.root = base / "project"
        self.root.mkdir()
        self.enterContext(patch.object(engine, "HOME", base / "gateway"))
        self.enterContext(patch.object(config, "HOME", base / "gateway"))
        self.cfg = SimpleNamespace(limit=2, approval=1, idle=60)
        self.profile = config.Profile(
            "freehand",
            "freehand",
            "test",
            "/unused",
            self.root,
            ("local",),
            {
                "provider": "openai-chat",
                "api_base": "http://127.0.0.1:10000/v1",
                "model": "local",
            },
        )
        self.events = []

        async def client(message):
            self.events.append(message)
            if message.get("method") == "item/commandExecution/requestApproval":
                await self.host.handle(
                    client, {"id": message["id"], "result": {"decision": "decline"}}
                )

        self.client = client
        self.enterContext(
            patch.object(
                config, "sandbox", return_value=("/usr/bin/bwrap", "--unshare-all")
            )
        )
        await self.open("full")

    async def open(self, mode):
        if hasattr(self, "host"):
            await self.host.close()
        self.host = engine.Host(
            self.cfg,
            replace(self.profile, mobile_approval=mode),
            "test",
            {},
            CommandProbe,
        )

    async def asyncTearDown(self):
        await self.host.close()

    async def ask(self, method, **params):
        return await self.host.request(self.client, method, params)

    async def run_command(self, key, cmd, **extra):
        self.events.clear()
        await self.ask(
            "turn/start", threadId=key, input=[{"type": "text", "text": cmd}], **extra
        )
        async with asyncio.timeout(3):
            while key in self.host.active:
                await asyncio.sleep(0.01)
        last = self.host.store.turns(key)[-1]["items"][-1]["text"]
        requests = [
            e
            for e in self.events
            if e.get("method") == "item/commandExecution/requestApproval"
        ]
        self.assertEqual(len(requests), int(last == "denied"))
        return last

    async def test_defaults_switch_resume_and_no_stale_escalation(self):
        cfg = (await self.ask("config/read"))["config"]
        self.assertEqual(
            (cfg["approval_policy"], cfg["sandbox_mode"]),
            ("never", "danger-full-access"),
        )
        start = await self.ask("thread/start")
        key = start["thread"]["id"]
        self.assertEqual(start["sandbox"]["type"], "dangerFullAccess")
        self.assertEqual(await self.run_command(key, "ordinary"), "allowed")
        await self.ask(
            "thread/settings/update",
            threadId=key,
            approvalPolicy="on-request",
            approvalsReviewer="user",
            sandboxPolicy={"type": "workspaceWrite", "writableRoots": ["/mnt/c"]},
        )
        self.assertEqual(
            self.events[-1]["params"]["threadSettings"]["approvalPolicy"], "on-request"
        )
        await self.open("full")
        resumed = await self.ask(
            "thread/resume",
            threadId=key,
            approvalPolicy="never",
            sandbox="danger-full-access",
        )
        self.assertEqual(resumed["sandbox"]["type"], "workspaceWrite")
        self.assertNotIn("/mnt/c", json.dumps(resumed))
        self.assertEqual(
            await self.run_command(
                key,
                "pwd",
                approvalPolicy="never",
                sandboxPolicy={"type": "dangerFullAccess"},
            ),
            "denied",
        )
        await self.ask(
            "thread/settings/update",
            threadId=key,
            approvalsReviewer="auto_review",
            approvalPolicy="on-request",
        )
        self.assertEqual(
            (await self.ask("thread/resume", threadId=key))["approvalsReviewer"],
            "auto_review",
        )
        self.assertEqual(await self.run_command(key, "pwd"), "allowed")
        self.assertEqual(
            await self.run_command(key, "freehand mcp tools omni"), "allowed"
        )
        for cmd in (
            "pwd && other",
            "pwd\nother",
            "freehand mcp call omni write",
            "ls > file",
        ):
            self.assertEqual(await self.run_command(key, cmd), "denied")
        await self.ask(
            "thread/settings/update",
            threadId=key,
            approvalPolicy="never",
            sandboxPolicy={"type": "dangerFullAccess"},
        )
        self.assertEqual(await self.run_command(key, "ordinary"), "allowed")
        self.assertNotIn("_mobileApproval", json.dumps(await self.ask("thread/list")))
        await self.open(None)
        self.assertEqual(
            (await self.ask("thread/resume", threadId=key))["approvalPolicy"],
            "on-request",
        )
        with self.assertRaises(ValueError):
            await self.ask(
                "thread/settings/update", threadId=key, approvalPolicy="never"
            )
        self.assertEqual(await self.run_command(key, "ordinary"), "denied")

    async def test_device_preferences_and_legacy_threads(self):
        await self.open(None)
        old = (await self.ask("thread/start"))["thread"]["id"]
        await self.open("full")
        self.assertEqual(
            (await self.ask("thread/resume", threadId=old))["approvalPolicy"], "never"
        )
        await self.ask(
            "config/batchWrite",
            edits=[
                dict(keyPath=k, value=v)
                for k, v in (
                    ("approval_policy", "on-request"),
                    ("sandbox_mode", "workspace-write"),
                    ("approvals_reviewer", "user"),
                )
            ],
        )
        await self.open("full")
        self.assertEqual(
            (await self.ask("config/read"))["config"]["approval_policy"], "on-request"
        )
        key = (await self.ask("thread/start"))["thread"]["id"]
        self.assertEqual(await self.run_command(key, "ordinary"), "denied")
        await self.ask("config/value/write", keyPath="approval_policy", value="never")
        self.assertEqual((await self.ask("thread/start"))["approvalPolicy"], "never")
        with self.assertRaises(ValueError):
            await self.ask(
                "thread/settings/update", threadId=key, permissions="unknown"
            )
        with self.assertRaises(ValueError):
            await self.ask(
                "config/value/write", keyPath="sandbox_mode", value="unknown"
            )
        self.assertEqual(
            (await self.ask("config/read"))["config"]["approval_policy"], "never"
        )

    async def test_no_automatic_decisions_outside_verified_worker(self):
        key = (await self.ask("thread/start"))["thread"]["id"]
        with patch.object(config, "sandbox", return_value=()):
            self.assertEqual(await self.run_command(key, "pwd"), "denied")
        with self.assertRaises(ValueError):
            replace(self.profile, kind="echo", mobile_approval="full")
        with self.assertRaises(ValueError):
            replace(self.profile, mobile_approval="unknown")

    async def test_fork_keeps_stricter_source_policy(self):
        source = await self.ask("thread/start", approvalPolicy="on-request",
                                sandbox="workspace-write")
        child = await self.ask("thread/fork", threadId=source["thread"]["id"])
        self.assertEqual(child["approvalPolicy"], "on-request")
        self.assertEqual(await self.run_command(child["thread"]["id"], "ordinary"), "denied")

    async def test_temporary_readonly_cannot_auto_approve(self):
        from agw.mobile_approval import permits
        worker = SimpleNamespace(ctx=SimpleNamespace(
            agent="freehand", prefix=("/usr/bin/bwrap", "--unshare-all")
        ))
        self.assertFalse(permits(self.host.profile, {"_tempReadOnly": True}, worker, "ls"))
