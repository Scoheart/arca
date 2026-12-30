"""Isolated protocol and backend checks for the Arca Luna model picker."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend


class LunaPickerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        home = root / "gateway"
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(root), "AGW_HOME": str(home)})
        )
        self.enterContext(patch.object(config, "HOME", home))
        self.enterContext(patch.object(engine, "HOME", home))
        self.enterContext(patch.object(config, "sandbox", return_value=()))
        self.profile = config.Profile(
            "freehand",
            "freehand",
            "Mac M4 - Freehand",
            "/unused",
            root,
            ("openai/gpt-6-luna",),
            {
                "provider": "openai-responses",
                "api_base": "https://ai-gateway.scoheart.com/api/model/v1",
                "model_display_name": "GPT-6 Luna",
            },
        )
        self.calls = []
        calls = self.calls

        class FakeBackend(Backend):
            async def run(self, prompt, emit, approve):
                calls.append((self.ctx.model, self.ctx.options.get("_effort")))
                await emit({"type": "session", "id": "synthetic-session"})
                await emit({"type": "text", "delta": "ok"})

        self.factory = FakeBackend
        self.cfg = SimpleNamespace(limit=5, approval=1, idle=60)
        self.host = engine.Host(self.cfg, self.profile, "test", {}, self.factory)
        self.events = []

    async def asyncTearDown(self):
        await self.host.close()

    async def client(self, event):
        self.events.append(json.loads(json.dumps(event)))

    async def ask(self, method, **params):
        return await self.host.request(self.client, method, params)

    async def turn(self, key, **params):
        await self.ask(
            "turn/start",
            threadId=key,
            input=[{"type": "text", "text": "synthetic"}],
            **params,
        )
        async with asyncio.timeout(3):
            while key in self.host.active:
                await asyncio.sleep(0.01)
        self.assertEqual(self.host.store.turns(key)[-1]["status"], "completed")

    async def test_picker_and_provider_are_consistent(self):
        models = (await self.ask("model/list"))["data"]
        self.assertEqual(len(models), 1)
        model = models[0]
        self.assertEqual((model["id"], model["model"]), ("gpt-6-luna", "gpt-6-luna"))
        self.assertEqual(model["displayName"], "GPT-6 Luna")
        self.assertEqual(model["defaultReasoningEffort"], "medium")
        self.assertEqual(
            [x["reasoningEffort"] for x in model["supportedReasoningEfforts"]],
            ["none", "low", "medium", "high", "xhigh", "max"],
        )
        cfg = (await self.ask("config/read"))["config"]
        self.assertEqual(cfg["model"], "gpt-6-luna")
        self.assertEqual(cfg["model_provider"], "scoheart-ai-gateway")
        providers = await self.ask("modelProvider/list")
        self.assertEqual(providers["defaultProviderId"], "scoheart-ai-gateway")
        self.assertEqual(providers["data"][0]["id"], "scoheart-ai-gateway")
        modes = await self.ask("collaborationMode/list")
        self.assertIsInstance(modes["data"], list)

    async def test_legacy_and_new_model_names(self):
        for name in ("freehand/default", "openai/gpt-6-luna", "gpt-6-luna"):
            with self.subTest(name=name):
                result = await self.ask("thread/start", model=name)
                self.assertEqual(result["model"], "gpt-6-luna")
                self.assertEqual(result["modelProvider"], "scoheart-ai-gateway")
                self.assertNotIn("_effort", json.dumps(result))
        with self.assertRaises(ValueError):
            await self.ask("thread/start", model="unknown")

    async def test_effort_updates_turns_and_persistent_resume(self):
        result = await self.ask("thread/start", model="gpt-6-luna")
        key = result["thread"]["id"]
        await self.ask("thread/settings/update", threadId=key, effort="high")
        updates = [
            e for e in self.events if e.get("method") == "thread/settings/updated"
        ]
        self.assertTrue(updates)
        self.assertEqual(updates[-1]["params"]["threadSettings"]["effort"], "high")
        await self.host.close()
        self.host = engine.Host(self.cfg, self.profile, "test", {}, self.factory)
        resumed = await self.ask("thread/resume", threadId=key)
        self.assertEqual(resumed["reasoningEffort"], "high")
        self.assertNotIn("_effort", json.dumps(resumed))
        await self.turn(key)
        await self.turn(key, effort="low")
        await self.turn(key, effort="xhigh")
        self.assertEqual(
            self.calls,
            [("openai/gpt-6-luna", e) for e in ("high", "low", "xhigh")],
        )
        await self.host.close()
        self.host = engine.Host(self.cfg, self.profile, "test", {}, self.factory)
        resumed = await self.ask("thread/resume", threadId=key)
        self.assertNotIn("_effort", json.dumps(resumed))
        self.assertEqual(len(resumed["thread"]["turns"]), 3)
        await self.turn(key)
        self.assertEqual(self.calls[-1][0], "openai/gpt-6-luna")
        self.assertNotIn(
            "_effort", json.dumps(await self.ask("thread/read", threadId=key))
        )

    async def test_invalid_effort_rejected(self):
        key = (await self.ask("thread/start"))["thread"]["id"]
        with self.assertRaises(ValueError):
            await self.ask("thread/settings/update", threadId=key, effort="invalid")
        with self.assertRaises(ValueError):
            await self.ask(
                "turn/start",
                threadId=key,
                effort="invalid",
                input=[{"type": "text", "text": "synthetic"}],
            )
        self.assertFalse(self.host.active)
        self.assertEqual(self.calls, [])

    async def test_picker_writes_persist_default_for_new_threads(self):
        written = await self.ask(
            "config/value/write", keyPath="model_reasoning_effort", value="high"
        )
        self.assertEqual(written["status"], "ok")
        self.assertEqual(
            (await self.ask("config/read"))["config"]["model_reasoning_effort"],
            "high",
        )
        written = await self.ask(
            "config/batchWrite",
            expectedVersion=written["version"],
            filePath=written["filePath"],
            edits=[
                {"keyPath": "model", "value": "gpt-6-luna"},
                {"keyPath": "model_provider", "value": "scoheart-ai-gateway"},
                {"keyPath": "model_reasoning_effort", "value": "low"},
            ],
        )
        self.assertEqual(written["status"], "ok")
        await self.host.close()
        self.host = engine.Host(self.cfg, self.profile, "test", {}, self.factory)
        self.assertEqual(
            (await self.ask("config/read"))["config"]["model_reasoning_effort"], "low"
        )
        started = await self.ask("thread/start")
        self.assertEqual(started["reasoningEffort"], "low")
        await self.turn(started["thread"]["id"])
        self.assertEqual(self.calls[-1], ("openai/gpt-6-luna", "low"))

    async def test_picker_writes_reject_unsafe_and_partial_changes(self):
        written = await self.ask(
            "config/value/write", keyPath="model_reasoning_effort", value="high"
        )
        invalid = [
            {"keyPath": "approval_policy", "value": "never"},
            {"keyPath": "model_provider", "value": "other"},
            {"keyPath": "model", "value": "other"},
            {"keyPath": "model_reasoning_effort", "value": "invalid"},
            {"keyPath": "model_reasoning_effort", "value": ["high"]},
            {
                "keyPath": "model",
                "value": "gpt-6-luna",
                "filePath": str(self.profile.root / "outside.json"),
            },
            {
                "keyPath": "model",
                "value": "gpt-6-luna",
                "filePath": str(self.host.preferences.parent / ".." / "outside.json"),
            },
            {"keyPath": "model", "value": "gpt-6-luna", "expectedVersion": "stale"},
        ]
        for edit in invalid:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                await self.ask("config/value/write", **edit)
        with self.assertRaises(ValueError):
            await self.ask(
                "config/batchWrite",
                expectedVersion=written["version"],
                edits=[
                    {"keyPath": "model_reasoning_effort", "value": "low"},
                    {"keyPath": "sandbox_mode", "value": "danger-full-access"},
                ],
            )
        self.assertEqual(
            (await self.ask("config/read"))["config"]["model_reasoning_effort"],
            "high",
        )
        self.assertEqual(self.host.preference_version, written["version"])
        self.assertFalse((self.profile.root / "outside.json").exists())
