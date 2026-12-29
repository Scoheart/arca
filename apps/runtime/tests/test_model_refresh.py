"""Isolated model changes, worker lifetimes and catalog pagination."""

import asyncio
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend

try:
    from . import mobile_scenario as mobile
except ImportError:
    import mobile_scenario as mobile


class ModelRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agw-model-refresh-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        home = self.base / "gateway"
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.base), AGW_HOME=str(home))
        )
        self.enterContext(patch.object(config, "HOME", home))
        self.enterContext(patch.object(engine, "HOME", home))
        if sys.platform == "linux":
            # This fixture uses in-memory MockWorker even for macOS-only adapters.
            # Fail any attempted exec instead of requiring an installed native tool.
            self.enterContext(patch.object(config, "sandbox", return_value=("/usr/bin/false",)))
        self.started = asyncio.Queue()
        self.resume = asyncio.Event()
        self.workers = []
        test = self

        class MockWorker(Backend):
            def __init__(self, ctx):
                super().__init__(ctx)
                self.closed = False
                test.workers.append(self)

            async def run(self, prompt, emit, approve):
                test.started.put_nowait(
                    (
                        self,
                        self.ctx.model,
                        self.ctx.options.get("_effort"),
                        self.ctx.session_id,
                    )
                )
                if not self.ctx.session_id:
                    await emit({"type": "session", "id": "native-" + str(id(self))})
                if prompt == "hold":
                    await test.resume.wait()
                await emit({"type": "text", "delta": "synthetic reply"})

            async def close(self):
                self.closed = True

        self.worker = MockWorker
        self.cfg = SimpleNamespace(limit=4, approval=1, idle=60)

    def profile(self, kind, key=None, count=2):
        names = tuple(f"model-{n:03}" for n in range(count))
        return config.Profile(
            key or kind,
            kind,
            "Synthetic",
            "/synthetic/cli",
            self.project,
            names,
            {
                "model_capabilities": {
                    name: {"efforts": ["low", "high"], "default_effort": "low"}
                    for name in names
                }
            },
        )

    async def client(self, message):
        pass

    async def ask(self, host, method, **params):
        return await host.request(self.client, method, params)

    async def thread(self, host):
        result = await self.ask(host, "thread/start", cwd=str(self.project))
        return result["thread"]["id"]

    async def send(self, host, key, ident, prompt):
        return await self.ask(
            host, "turn/start", **mobile.turn_params(key, ident, prompt)
        )

    async def finish(self, host, key):
        async with asyncio.timeout(3):
            while key in host.active:
                await asyncio.sleep(0.005)
        self.assertEqual(host.store.turns(key)[-1]["status"], "completed")

    async def test_resume_model_and_effort_only_rebuild_target(self):
        for kind in ("antigravity", "droid", "opencode", "kilo"):
            with self.subTest(kind=kind):
                host = engine.Host(
                    self.cfg, self.profile(kind), "test", {}, self.worker
                )
                other = engine.Host(
                    self.cfg,
                    self.profile(kind, "other-" + kind),
                    "test",
                    {},
                    self.worker,
                )
                try:
                    key, other_key = await self.thread(host), await self.thread(other)
                    await self.send(host, key, "first", "first")
                    first, model, effort, sid = await asyncio.wait_for(
                        self.started.get(), 3
                    )
                    await self.finish(host, key)
                    self.assertEqual((model, effort, sid), ("model-000", "low", None))
                    await self.send(other, other_key, "other", "hold")
                    other_worker, _, _, _ = await asyncio.wait_for(
                        self.started.get(), 3
                    )
                    with self.assertRaises(ValueError):
                        await self.ask(
                            other,
                            "thread/settings/update",
                            threadId=other_key,
                            model="model-001",
                        )
                    await self.ask(
                        host,
                        "thread/settings/update",
                        threadId=key,
                        model="model-001",
                        effort="high",
                    )
                    await self.send(host, key, "second", "second")
                    second, model, effort, native = await asyncio.wait_for(
                        self.started.get(), 3
                    )
                    await self.finish(host, key)
                    self.assertIsNot(first, second)
                    self.assertTrue(first.closed)
                    self.assertEqual((model, effort), ("model-001", "high"))
                    self.assertEqual(native, "native-" + str(id(first)))
                    self.assertFalse(other_worker.closed)
                    self.assertIn(other_key, other.active)
                    # A launch-only effort change also needs a new worker for Antigravity.
                    if kind == "antigravity":
                        await self.ask(
                            host, "thread/settings/update", threadId=key, effort="low"
                        )
                        await self.send(host, key, "third", "third")
                        third, model, effort, native = await asyncio.wait_for(
                            self.started.get(), 3
                        )
                        await self.finish(host, key)
                        self.assertIsNot(second, third)
                        self.assertTrue(second.closed)
                        self.assertEqual((model, effort), ("model-001", "low"))
                        self.assertEqual(native, "native-" + str(id(first)))
                    self.resume.set()
                    await self.finish(other, other_key)
                    self.resume.clear()
                finally:
                    self.resume.set()
                    await host.close()
                    await other.close()
                    self.resume.clear()

    async def test_native_locked_backends_require_new_thread(self):
        host = engine.Host(self.cfg, self.profile("pi"), "test", {}, self.worker)
        try:
            key = await self.thread(host)
            await self.send(host, key, "first", "first")
            await asyncio.wait_for(self.started.get(), 3)
            await self.finish(host, key)
            with self.assertRaises(ValueError):
                await self.ask(
                    host, "thread/settings/update", threadId=key, model="model-001"
                )
            self.assertEqual(host.store.read(key)[0]["model"], "model-000")
        finally:
            await host.close()

    async def test_turn_pins_profile_before_worker_start(self):
        host = engine.Host(
            self.cfg, self.profile("antigravity"), "test", {}, self.worker
        )
        entered, proceed = asyncio.Event(), asyncio.Event()
        original = host.engine
        snapshots = []

        async def delayed(meta, native, profile):
            snapshots.append(profile)
            entered.set()
            await proceed.wait()
            return await original(meta, native, profile)

        try:
            key = await self.thread(host)
            initial = host.profile
            with patch.object(host, "engine", delayed):
                await self.send(host, key, "first", "first")
                await asyncio.wait_for(entered.wait(), 3)
                await self.ask(
                    host,
                    "config/batchWrite",
                    edits=[
                        {"keyPath": "model", "value": "model-001"},
                        {"keyPath": "model_reasoning_effort", "value": "high"},
                    ],
                )
                self.assertIsNot(host.profile, initial)
                proceed.set()
                _, model, effort, _ = await asyncio.wait_for(self.started.get(), 3)
                await self.finish(host, key)
            self.assertIs(snapshots[0], initial)
            self.assertEqual((model, effort), ("model-000", "low"))
        finally:
            proceed.set()
            await host.close()

    async def test_model_pages_and_unique_default(self):
        host = engine.Host(
            self.cfg, self.profile("droid", count=113), "test", {}, self.worker
        )
        try:
            await self.ask(
                host, "config/value/write", keyPath="model", value="model-075"
            )
            models, cursor = [], None
            for size in (50, 50, 13):
                result = await self.ask(
                    host, "model/list", **({"cursor": cursor} if cursor else {})
                )
                self.assertEqual(len(result["data"]), size)
                models.extend(result["data"])
                cursor = result["nextCursor"]
            self.assertIsNone(cursor)
            self.assertEqual(len({m["id"] for m in models}), 113)
            self.assertEqual(
                [m["model"] for m in models if m["isDefault"]], ["model-075"]
            )
            cfg = (await self.ask(host, "config/read"))["config"]
            self.assertEqual(cfg["model"], "model-075")
            with self.assertRaises(ValueError):
                await self.ask(host, "model/list", cursor="unknown")
        finally:
            await host.close()
