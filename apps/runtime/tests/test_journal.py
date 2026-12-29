"""Content-free diagnostic snapshots and transport delivery outcomes."""

import asyncio
import json
import stat
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import service
from agw.journal import Journal, NotificationTrace


class JournalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.object(service, "HOME", self.home))
        self.profile = SimpleNamespace(key="freehand")
        self.cfg = SimpleNamespace(profiles={"freehand": self.profile})

    def test_freehand_failure_redaction(self):
        from agw.backend import FreehandTurnError
        from agw.freehand_worker import RequestLimits

        limits = RequestLimits(SimpleNamespace(_send_request=None))
        journal = Journal(self.home, self.cfg.profiles)
        for event, expected in [
            ({"status": "context_full"}, "context_full"),
            ({"status": "error", "not_sent": ["private"]}, "session_busy"),
            ({"status": "error"}, "worker_failed"),
        ]:
            event["summary"] = "private provider message"
            failure = limits.classify(event)
            self.assertEqual(failure["reason"], expected)
            self.assertNotIn("private", str(failure))
        limits.compaction_failed = True
        self.assertEqual(limits.classify({"status": "context_full"})["reason"], "compaction_failed")
        limits.reset()
        self.assertEqual(limits.classify(event)["reason"], "worker_failed")
        self.assertNotIn("private", str(FreehandTurnError("private reason")))
        row = journal.log("freehand", "worker/completed")
        row.update(reason="context_full", httpStatus=400, summary="private", retryAfterSec=1,
                   timingsMs={"context/compactionFailed": 18, "private": 1})
        projected = journal.project(row, row["atMs"])
        self.assertEqual(projected["reason"], "context_full")
        self.assertEqual(projected["httpStatus"], 400)
        self.assertNotIn("retryAfterSec", projected)
        self.assertEqual(projected["timingsMs"], {"context/compactionFailed": 18})
        self.assertNotIn("private", str(projected))

    async def test_tool_metrics_only_and_revalidate_disk_fields(self):
        journal = Journal(self.home, self.cfg.profiles)
        trace = NotificationTrace(journal.log, "freehand")
        item = dict(
            type="commandExecution",
            command="private-command",
            commandActions=[dict(type="search", query="private-query")],
            status="failed",
            exitCode=7,
            durationMs=32,
            aggregatedOutput="private-output",
        )
        trace.record(dict(method="item/completed", params=dict(item=item)), "sent")
        row = journal.rows[-1]
        self.assertNotIn("private-", json.dumps(row))
        projected = journal.project(row, row["atMs"])
        self.assertEqual(projected["toolAction"], "search")
        self.assertEqual(projected["toolStatus"], "failed")
        self.assertEqual(projected["toolExitCode"], 7)
        self.assertEqual(projected["toolMs"], 32)
        dirty = dict(
            row, toolAction="private-token", toolStatus="private-err", toolMs=True
        )
        clean = journal.project(dirty, row["atMs"])
        self.assertNotIn("private-", json.dumps(clean))
        self.assertNotIn("toolMs", clean)

    async def test_worker_result_and_notification_delivery_survive_restart(self):
        svc = service.Service(self.cfg)

        class Transport:
            fail = False

            async def call(self, op, host, **kwargs):
                if self.fail:
                    raise OSError("private-transport-error")

        class Host:
            profile = self.profile

            def disconnect(self, conn):
                pass

        transport = Transport()
        client = service.Connection(transport, Host(), "private-connection", svc.log)
        try:
            svc.turn_finished("freehand", "completed", 42)
            payload = {
                "method": "turn/completed",
                "params": {
                    "threadId": "private-thread",
                    "turn": {"id": "private-turn", "text": "private-message"},
                },
            }
            await client(payload)
            for _ in range(2):
                await client(
                    {
                        "method": "item/agentMessage/delta",
                        "params": {"delta": "private-delta", "itemId": "private-item"},
                    }
                )
            transport.fail = True
            with self.assertRaises(OSError):
                await client({"method": "turn/completed", "params": payload["params"]})
            svc.flush_events()
            file = self.home / "events.json"
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            raw = file.read_text()
            self.assertNotIn("private-", raw)
            rows = json.loads(raw)
            self.assertTrue(
                any(
                    r["event"] == "worker/completed" and r.get("outcome") == "completed"
                    for r in rows
                )
            )
            self.assertTrue(
                any(
                    r["event"] == "turn/completed" and r.get("outcome") == "sent"
                    for r in rows
                )
            )
            self.assertTrue(
                any(
                    r["event"] == "turn/completed" and r.get("outcome") == "sendFailed"
                    for r in rows
                )
            )
            self.assertTrue(
                any(
                    r["event"] == "item/agentMessage/delta" and r.get("chunks") == 2
                    for r in rows
                )
            )
            restored = service.Service(self.cfg)
            self.assertEqual(list(restored.proc_events), rows)
        finally:
            client.disconnect()
            await asyncio.gather(client.task, return_exceptions=True)

    async def test_allowlist_retention_and_bounds(self):
        svc = service.Service(self.cfg)
        now = time.time_ns() // 1_000_000
        row = svc.log("freehand", "config/read")
        row.update(
            path="/private/path",
            clientId="private-client",
            threadId="private-thread",
            turnId="private-turn",
            prompt="private-prompt",
            token="private-token",
            error="private-error",
            reason="private-reason",
            stage="private-stage",
            outcome="private-outcome",
        )
        svc.log("unconfigured-private-agent", "turn/start")
        svc.log("freehand", "private-method")
        svc.log("freehand", "thread/list")["atMs"] = now - 86_400_001
        svc.log("freehand", "thread/start")["atMs"] = now + 60_000
        svc.flush_events()
        raw = (self.home / "events.json").read_text()
        self.assertNotIn("private-", raw)
        self.assertNotIn("/private/path", raw)
        rows = json.loads(raw)
        self.assertTrue(any(r["event"] == "config/read" for r in rows))
        self.assertFalse(
            any(r["event"] in ("thread/list", "thread/start") for r in rows)
        )
        for row in rows:
            self.assertLessEqual(
                set(row),
                {
                    "at",
                    "atMs",
                    "eventRef",
                    "agent",
                    "event",
                    "code",
                    "durationMs",
                    "chunks",
                    "outcome",
                    "stage",
                    "reason",
                },
            )
        for n in range(305):
            svc.log("freehand", "model/list")["durationMs"] = n
        svc.flush_events()
        restored = service.Service(self.cfg)
        self.assertEqual(len(restored.proc_events), 300)
        self.assertEqual(restored.proc_events[-1]["durationMs"], 304)

    async def test_storage_failure_fallback_and_deferred_completion(self):
        svc = service.Service(self.cfg)
        row = svc.log("freehand", "config/read")
        row["prompt"] = "private-data"
        with patch.object(
            svc.journal.history, "append", side_effect=OSError("private-error")
        ):
            recent = await svc.control({"op": "logs"})
            self.assertTrue(svc.journal.degraded)
            self.assertEqual(len(recent), 1)
            self.assertNotIn("private", json.dumps(recent))
        await svc.journal.sync()
        for _ in range(330):
            svc.log("freehand", "model/list")
        row.update(code=0, outcome="ok", durationMs=900)
        rows = await svc.control({"op": "logs", "limit": 500})
        self.assertFalse(svc.journal.degraded)
        self.assertEqual(len(rows), 331)
        self.assertEqual(rows[0]["durationMs"], 900)
        self.assertNotIn("private", json.dumps(rows))

    async def test_malformed_insecure_and_linked_snapshots(self):
        file = self.home / "events.json"
        file.write_text("{malformed")
        file.chmod(0o600)
        self.assertFalse(service.Service(self.cfg).proc_events)
        row = {
            "atMs": time.time_ns() // 1_000_000,
            "agent": "freehand",
            "event": "model/list",
        }
        file.write_text(json.dumps([None, 3, {"agent": "unknown"}, row]))
        self.assertEqual(len(service.Service(self.cfg).proc_events), 1)
        file.chmod(0o644)
        self.assertFalse(service.Service(self.cfg).proc_events)
        file.unlink()
        target = self.home / "target"
        target.write_text("private-target")
        target.chmod(0o600)
        file.symlink_to(target)
        svc = service.Service(self.cfg)
        self.assertFalse(svc.proc_events)
        svc.log("freehand", "initialize")
        svc.flush_events()
        self.assertEqual(target.read_text(), "private-target")
