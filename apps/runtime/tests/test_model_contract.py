"""Synthetic model picker and worker routing contracts for every native adapter."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import catalog, config, engine
from agw.backend import Backend

try:
    from . import mobile_scenario as mobile
except ImportError:
    import mobile_scenario as mobile


KINDS = tuple(k for k in catalog.ADAPTERS if k != "echo")


class ModelContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        home = self.base / "gateway"
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(self.base), "AGW_HOME": str(home)})
        )
        self.enterContext(patch.object(config, "HOME", home))
        self.enterContext(patch.object(engine, "HOME", home))
        if sys.platform == "linux":
            # This fixture uses in-memory MockWorker even for macOS-only adapters.
            # Fail any attempted exec instead of requiring an installed native tool.
            self.enterContext(patch.object(config, "sandbox", return_value=("/usr/bin/false",)))
        self.cfg = SimpleNamespace(limit=3, approval=1, idle=60)
        self.calls = []
        calls = self.calls

        class MockWorker(Backend):
            async def run(self, prompt, emit, approve):
                calls.append(
                    (self.ctx.agent, self.ctx.model, self.ctx.options.get("_effort"))
                )
                await emit({"type": "text", "delta": "synthetic reply"})

        self.worker = MockWorker

    def profile(self, kind, explicit=False):
        options = {
            "api_base": "https://private.invalid/v1",
            "api_key_env": "SYNTHETIC_API_KEY",
        }
        models = ("",)
        if explicit:
            models = ("first-model", "second-model")
            options["model_capabilities"] = {
                "first-model": {"display_name": "First"},
                "second-model": {"display_name": "Second"},
            }
        return config.Profile(
            kind, kind, "Mac · Device", "/synthetic", self.project, models, options
        )

    async def client(self, message):
        pass

    async def ask(self, host, method, **params):
        return await host.request(self.client, method, params)

    async def assert_picker(self, host, explicit):
        cfg = (await self.ask(host, "config/read"))["config"]
        models = (await self.ask(host, "model/list"))["data"]
        defaults = [m for m in models if m["isDefault"]]
        self.assertEqual(len(defaults), 1)
        default = defaults[0]
        self.assertEqual(default["model"], cfg["model"])
        self.assertNotEqual(default["displayName"], host.profile.label)
        if explicit:
            self.assertEqual(default["displayName"], "First")
        self.assertEqual(default["supportedReasoningEfforts"], [])
        self.assertEqual(default["defaultReasoningEffort"], "none")
        self.assertIsNone(cfg.get("model_reasoning_effort"))
        providers = await self.ask(host, "modelProvider/list")
        self.assertEqual(providers["defaultProviderId"], cfg["model_provider"])
        self.assertEqual(
            sum(p["id"] == cfg["model_provider"] for p in providers["data"]), 1
        )
        modes = await self.ask(host, "collaborationMode/list")
        modes_default = [m for m in modes["data"] if m["mode"] == "default"]
        self.assertEqual(len(modes_default), 1)
        self.assertEqual(modes_default[0]["model"], cfg["model"])
        serialized = json.dumps([cfg, models, providers, modes])
        self.assertNotIn("private.invalid", serialized)
        self.assertNotIn("SYNTHETIC_API_KEY", serialized)
        return cfg, models

    async def test_unknown_models_do_not_invent_capabilities(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                host = engine.Host(
                    self.cfg, self.profile(kind), "test", {}, self.worker
                )
                try:
                    await self.assert_picker(host, False)

                    async def rpc(method, **params):
                        return await self.ask(host, method, **params)

                    await mobile.select_model(rpc)
                finally:
                    await host.close()

    async def test_published_selection_survives_restart_and_reaches_worker(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                profile = self.profile(kind, True)
                host = engine.Host(self.cfg, profile, "test", {}, self.worker)
                try:
                    await self.assert_picker(host, True)
                    await self.ask(
                        host,
                        "config/batchWrite",
                        edits=[
                            {"keyPath": "model", "value": "second-model"},
                            {"keyPath": "model_provider", "value": kind},
                            {"keyPath": "model_reasoning_effort", "value": None},
                        ],
                    )
                    with self.assertRaises(ValueError):
                        await self.ask(
                            host,
                            "config/batchWrite",
                            edits=[
                                {"keyPath": "model", "value": "first-model"},
                                {"keyPath": "model_reasoning_effort", "value": "high"},
                            ],
                        )
                    self.assertEqual(host.profile.default, "second-model")
                    with self.assertRaises(ValueError):
                        await self.ask(
                            host,
                            "config/value/write",
                            keyPath="model",
                            value="unpublished",
                        )
                finally:
                    await host.close()
                host = engine.Host(self.cfg, profile, "test", {}, self.worker)
                try:
                    cfg = (await self.ask(host, "config/read"))["config"]
                    self.assertEqual(cfg["model"], "second-model")
                    models = (await self.ask(host, "model/list"))["data"]
                    self.assertEqual(
                        [m["model"] for m in models if m["isDefault"]], ["second-model"]
                    )
                    started = await self.ask(
                        host,
                        "thread/start",
                        cwd=str(self.project),
                        model="second-model",
                    )
                    key = started["thread"]["id"]
                    legacy = await self.ask(
                        host,
                        "thread/start",
                        cwd=str(self.project),
                        model=kind + "/default",
                    )
                    self.assertEqual(legacy["model"], "second-model")
                    resumed = await self.ask(
                        host, "thread/resume", threadId=key, model="second-model"
                    )
                    self.assertEqual(resumed["model"], "second-model")
                    await self.ask(
                        host,
                        "turn/start",
                        **mobile.turn_params(key, "one", "synthetic"),
                    )
                    async with asyncio.timeout(3):
                        while host.active:
                            await asyncio.sleep(0.005)
                    self.assertEqual(host.store.turns(key)[-1]["status"], "completed")
                    self.assertEqual(self.calls[-1][:2], (kind, "second-model"))
                finally:
                    await host.close()

    async def test_mobile_picker_companion_resets_for_every_adapter(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                host = engine.Host(self.cfg, self.profile(kind, True), "test", {})
                try:
                    await self.ask(
                        host,
                        "config/batchWrite",
                        reloadUserConfig=True,
                        edits=[
                            {"keyPath": "approval_policy", "value": "on-request"},
                            {"keyPath": "model_provider", "value": None},
                            {"keyPath": "model", "value": "second-model"},
                            {"keyPath": "service_tier", "value": None},
                            {"keyPath": "model_reasoning_effort", "value": None},
                            {"keyPath": "profile", "value": None},
                        ],
                    )
                    cfg = (await self.ask(host, "config/read"))["config"]
                    self.assertEqual(cfg["model_provider"], kind)
                    self.assertEqual(cfg["model"], "second-model")
                    self.assertEqual(cfg["approval_policy"], "on-request")
                    self.assertEqual(
                        (await self.ask(host, "thread/start"))["model"], cfg["model"]
                    )
                finally:
                    await host.close()

    async def test_mobile_picker_projects_only_model_and_effort(self):
        from agw.discovery import parse_agy
        from agw.protocol import POLICY

        profile = config.Profile(
            "antigravity",
            "antigravity",
            "Synthetic",
            "/synthetic",
            self.project,
            ("",),
            {},
            discovered=parse_agy(
                "gemini-4-neon-medium\tGemini Neon (Medium)\n"
                "gemini-4-carbon-medium\tGemini Carbon (Medium)\n"
            ),
        )
        host = engine.Host(self.cfg, profile, "test", {}, self.worker)
        self.addAsyncCleanup(host.close)
        for name, value in (
            ("approval_policy", "never"),
            ("approvals_reviewer", "auto_review"),
            ("sandbox_mode", "danger-full-access"),
            ("sandbox_workspace_write.writable_roots", ["/private-synthetic"]),
            ("permissions", {"private-synthetic": True}),
        ):
            target = (
                "gemini-4-carbon"
                if host.profile.default == "gemini-4-neon"
                else "gemini-4-neon"
            )
            extra = {"keyPath": name, "value": value, "mergeStrategy": "replace"}
            model = {"keyPath": "model", "value": target, "mergeStrategy": "replace"}
            effort = {
                "keyPath": "model_reasoning_effort",
                "value": "medium",
                "mergeStrategy": "replace",
            }
            with self.subTest(policy=name):
                await self.ask(host, "config/batchWrite", edits=[extra, model, effort])
                cfg = (await self.ask(host, "config/read"))["config"]
                self.assertEqual(cfg["model"], target)
                self.assertEqual(cfg["approval_policy"], "on-request")
                self.assertEqual(cfg["approvals_reviewer"], "user")
                self.assertIsNone(cfg["sandbox_mode"])
                stored = json.loads(host.preferences.read_text())
                self.assertEqual(set(stored), {"model", "effort", "version"})
                self.assertEqual(stored["model"], target)
                started = await self.ask(host, "thread/start")
                self.assertEqual(started["model"], target)
                self.assertEqual(started["sandbox"], POLICY)
                self.assertEqual(started["approvalPolicy"], "on-request")
                for edits in (
                    [extra],
                    [extra, effort],
                    [model, extra],
                    [model, effort, extra, {"keyPath": "unknown", "value": None}],
                ):
                    with self.assertRaises(ValueError):
                        await self.ask(host, "config/batchWrite", edits=edits)
                self.assertEqual(json.loads(host.preferences.read_text()), stored)

    async def test_mobile_picker_mixed_capabilities_and_atomic_failures(self):
        from agw.discovery import parse_agy

        rows = parse_agy(
            "gemini-4-neon-medium\tGemini Neon (Medium)\n"
            "gemini-4-carbon-low\tGemini Carbon (Low)\n"
            "gemini-4-carbon-medium\tGemini Carbon (Medium)\n"
            "gemini-pro-orchestrator\tOrchestrator (Carbon)\n"
        )
        profile = config.Profile(
            "antigravity",
            "antigravity",
            "Synthetic",
            "/synthetic",
            self.project,
            ("",),
            {},
            discovered=rows,
        )
        host = engine.Host(self.cfg, profile, "test", {}, self.worker)
        self.addAsyncCleanup(host.close)

        async def pick(model, effort, *extras):
            return await self.ask(
                host,
                "config/batchWrite",
                edits=[
                    {"keyPath": k, "value": v, "mergeStrategy": "replace"}
                    for k, v in [
                        ("model", model),
                        ("model_reasoning_effort", effort),
                        *extras,
                    ]
                ],
            )

        fixed = "gemini-pro-orchestrator"
        carbon = "gemini-4-carbon"
        await pick(fixed, "medium", ("model_provider", "openai"))
        self.assertEqual(host.profile.default, fixed)
        self.assertIsNone(host.default_effort)
        await pick(carbon, "none", ("model", carbon))
        self.assertEqual(host.default_effort, "medium")
        self.assertEqual(
            host.profile.route({"model": carbon, "_effort": "medium"}),
            ("gemini-4-carbon-medium", None),
        )
        written = host.preferences.read_bytes()
        for field in [
            ("model", carbon),
            ("model_provider", "other"),
            ("model_providers.example.base_url", None),
            ("unknown", None),
        ]:
            with self.subTest(field=field[0]), self.assertRaises(ValueError):
                await pick(fixed, None, field)
            self.assertEqual(host.preferences.read_bytes(), written)
        await host.close()
        reopened = engine.Host(self.cfg, profile, "test", {}, self.worker)
        self.addAsyncCleanup(reopened.close)
        self.assertEqual((await self.ask(reopened, "thread/start"))["model"], carbon)
        self.assertEqual(
            (await self.ask(reopened, "model/list"))["data"][0]["model"], carbon
        )
