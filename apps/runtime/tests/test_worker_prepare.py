"""Deterministic opening-notification and worker preparation contracts."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine, service
from agw.backend import Backend
from agw.journal import TIMINGS


class Connection:
    def __init__(self):
        self.messages = []
        self.ack_id = None
        self.notice_key = None
        self.ack_entered = asyncio.Event()
        self.ack_release = asyncio.Event()
        self.notice_entered = asyncio.Event()
        self.notice_release = asyncio.Event()

    async def __call__(self, message):
        if self.ack_id is not None and message.get("id") == self.ack_id:
            self.ack_entered.set()
            await self.ack_release.wait()
        if (
            self.notice_key
            and message.get("method") == "turn/started"
            and message.get("params", {}).get("threadId") == self.notice_key
        ):
            self.notice_entered.set()
            await self.notice_release.wait()
        self.messages.append(message)


class Plan:
    def __init__(self, *, blocked=False, fail=False):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()
        self.fail = fail
        self.cancelled = False
        self.closed = False
        self.runs = 0
        if not blocked:
            self.release.set()


class WorkerPrepareTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-prepare-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        home, project = root / "gateway", root / "project"
        project.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(root), AGW_HOME=str(home)))
        for mod in (config, engine, service):
            self.enterContext(patch.object(mod, "HOME", home))
        self.plans = {}
        plans = self.plans

        class Worker(Backend):
            async def prepare(self, emit):
                plan = plans[self.ctx.state.name]
                plan.entered.set()
                try:
                    self.ctx.on_stage("worker/spawned")
                    await emit({"type": "timing", "stage": "private synthetic marker"})
                    await plan.release.wait()
                    if plan.fail:
                        raise RuntimeError("private synthetic marker")
                except asyncio.CancelledError:
                    plan.cancelled = True
                    raise
                finally:
                    plan.finished.set()

            async def run(self, prompt, emit, approve):
                plan = plans[self.ctx.state.name]
                plan.runs += 1
                await emit({"type": "session", "id": "native-synthetic"})
                await emit({"type": "session", "id": "native-synthetic"})
                await emit({"type": "text", "delta": "synthetic reply"})

            async def close(self):
                plans[self.ctx.state.name].closed = True

        profile = config.Profile("echo", "echo", "Synthetic", "", project, ("",), {})
        cfg = SimpleNamespace(profiles={"echo": profile}, limit=4, approval=1, idle=60)
        self.svc = service.Service(cfg)
        self.host = engine.Host(cfg, profile, "test", {}, Worker)
        self.host.on_timing = self.svc.timing
        self.host.on_turn_finished = self.svc.turn_finished
        self.conn = Connection()

    async def asyncTearDown(self):
        self.conn.ack_release.set()
        self.conn.notice_release.set()
        for plan in self.plans.values():
            plan.release.set()
        await self.host.close()

    async def thread(self, **kwargs):
        result = await self.host.request(self.conn, "thread/start", kwargs)
        key = result["thread"]["id"]
        self.plans[key] = Plan()
        return key

    async def handle_start(self, key, ident):
        return await self.host.handle(
            self.conn,
            {
                "id": ident,
                "method": "turn/start",
                "params": {
                    "threadId": key,
                    "clientUserMessageId": str(ident),
                    "input": [{"type": "text", "text": "private synthetic marker"}],
                },
            },
        )

    async def idle(self, key):
        async with asyncio.timeout(3):
            while key in self.host.active:
                await asyncio.sleep(0.005)

    async def wait(self, event):
        await asyncio.wait_for(event.wait(), 3)

    def methods(self, key):
        return [
            m["method"]
            for m in self.conn.messages
            if m.get("params", {}).get("threadId") == key and "method" in m
        ]

    async def test_ack_barrier_and_parallel_prepare_without_early_prompt(self):
        key = await self.thread()
        plan = self.plans[key] = Plan(blocked=True)
        self.conn.ack_id = 11
        self.conn.notice_key = key
        request = asyncio.create_task(self.handle_start(key, 11))
        try:
            await self.wait(self.conn.ack_entered)
            self.assertFalse(plan.entered.is_set())
            self.conn.ack_release.set()
            await self.wait(self.conn.notice_entered)
            await self.wait(plan.entered)
            plan.release.set()
            await self.wait(plan.finished)
            self.assertEqual(plan.runs, 0)
            self.conn.notice_release.set()
            await asyncio.wait_for(request, 3)
            await self.idle(key)
            self.assertEqual(plan.runs, 1)
            methods = self.methods(key)
            self.assertLess(
                methods.index("turn/started"), methods.index("item/agentMessage/delta")
            )
            self.assertEqual(methods.count("item/agentMessage/delta"), 1)
            self.assertEqual(methods.count("turn/completed"), 1)
            self.assertEqual(self.host.store.turns(key)[-1]["status"], "completed")
        finally:
            self.conn.ack_release.set()
            self.conn.notice_release.set()
            plan.release.set()
            await asyncio.gather(request, return_exceptions=True)

    async def test_prepare_failure_during_notice_does_not_submit(self):
        key = await self.thread()
        plan = self.plans[key] = Plan(blocked=True, fail=True)
        self.conn.notice_key = key
        request = asyncio.create_task(self.handle_start(key, 12))
        try:
            await self.wait(self.conn.notice_entered)
            await self.wait(plan.entered)
            plan.release.set()
            await self.wait(plan.finished)
            self.conn.notice_release.set()
            await asyncio.wait_for(request, 3)
            await self.idle(key)
            self.assertEqual(plan.runs, 0)
            self.assertTrue(plan.closed)
            self.assertNotIn(key, self.host.engines)
            self.assertEqual(self.host.store.turns(key)[-1]["status"], "failed")
        finally:
            self.conn.notice_release.set()
            plan.release.set()
            await asyncio.gather(request, return_exceptions=True)

    async def test_interrupt_during_notice_cancels_only_target_setup(self):
        first, second = await self.thread(), await self.thread()
        plan = self.plans[first] = Plan(blocked=True)
        self.conn.notice_key = first
        request = asyncio.create_task(self.handle_start(first, 13))
        try:
            await self.wait(self.conn.notice_entered)
            await self.wait(plan.entered)
            await self.handle_start(second, 14)
            await self.idle(second)
            self.assertEqual(self.plans[second].runs, 1)
            self.assertEqual(plan.runs, 0)
            running = self.host.active[first]
            await self.host.request(
                self.conn,
                "turn/interrupt",
                {"threadId": first, "turnId": running.turn["id"]},
            )
            await self.idle(first)
            self.assertTrue(plan.cancelled)
            self.assertTrue(plan.closed)
            self.assertFalse(self.plans[second].closed)
            self.assertNotIn(first, self.host.engines)
            self.assertIn(second, self.host.engines)
            self.assertEqual(self.host.store.turns(first)[-1]["status"], "interrupted")
            self.assertEqual(self.host.store.turns(second)[-1]["status"], "completed")
        finally:
            self.conn.notice_release.set()
            plan.release.set()
            await asyncio.gather(request, return_exceptions=True)

    async def test_stages_allowlisted_reuse_and_duplicate_session(self):
        key = await self.thread()
        with patch.object(
            self.host.store, "set_native", wraps=self.host.store.set_native
        ) as save:
            await self.handle_start(key, 15)
            await self.idle(key)
            await self.handle_start(key, 16)
            await self.idle(key)
            self.assertEqual(save.call_count, 1)
        events = list(self.svc.proc_events)
        names = [r["event"] for r in events]
        for name in (
            "worker/starting",
            "worker/created",
            "worker/spawned",
            "worker/prepared",
            "worker/running",
            "worker/firstEvent",
            "worker/sessionBound",
            "worker/firstText",
            "worker/reused",
        ):
            self.assertIn(name, TIMINGS)
            self.assertIn(name, names)
        self.assertEqual(names.count("worker/created"), 1)
        self.assertEqual(names.count("worker/reused"), 1)
        for start in (i for i, n in enumerate(names) if n == "worker/starting"):
            end = names.index("worker/firstText", start)
            segment = names[start : end + 1]
            for a, b in (
                ("worker/prepared", "worker/running"),
                ("worker/running", "worker/firstEvent"),
                ("worker/firstEvent", "worker/sessionBound"),
                ("worker/sessionBound", "worker/firstText"),
            ):
                self.assertLess(segment.index(a), segment.index(b))
        encoded = json.dumps(events)
        self.assertNotIn("private synthetic marker", encoded)
        self.assertNotIn("synthetic reply", encoded)
        self.assertNotIn("native-synthetic", encoded)
        self.assertIsNone(self.host.engines[key].ctx.on_stage)


if __name__ == "__main__":
    unittest.main()
