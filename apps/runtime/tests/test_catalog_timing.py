"""Offline catalog, configuration and timing contracts."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import Request

from agw import catalog, config, engine, service
from agw.backend import Backend, Context
from agw.freehand_worker import BoundChatAuth
from agw.turn import Turn


KINDS = {
    "opencode",
    "freehand",
    "kimi",
    "claude",
    "qoder",
    "codebuddy",
    "pi",
    "gemini",
    "antigravity",
    "droid",
    "copilot",
    "qwen",
    "kilo",
    "grok",
    "cursor",
    "amp",
    "auggie",
    "codex",
    "dsh",
    "cline",
    "zcode",
    "minimax",
    "junie",
    "goose",
    "vibe",
    "kiro",
    "devin",
}
TEMPLATE_KINDS = KINDS
READ_ONLY = KINDS - {"opencode", "freehand", "kimi", "claude", "qoder", "codebuddy", "droid", "copilot", "qwen", "kilo"}
WORKERS = {
    "opencode": "OpenCode",
    "freehand": "Freehand",
    "kimi": "Kimi",
    "claude": "SDKBackend",
    "qoder": "SDKBackend",
    "codebuddy": "SDKBackend",
    "pi": "Pi",
    "gemini": "Gemini",
    "antigravity": "Antigravity",
    "droid": "Droid",
    "copilot": "Copilot",
    "qwen": "Qwen",
    "kilo": "Kilo",
    "grok": "Grok",
    "cursor": "Cursor",
    "amp": "Amp",
    "auggie": "Auggie",
    "codex": "Codex",
    "dsh": "DeepSeek",
    "cline": "Cline",
    "zcode": "ZCode",
    "minimax": "MiniMax",
    "junie": "Junie",
    "goose": "Goose",
    "vibe": "Vibe",
    "kiro": "Kiro",
    "devin": "Devin",
    "echo": "Echo",
}


class CatalogTimingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.home = self.base / "gateway"
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(self.base), "AGW_HOME": str(self.home)})
        )
        for module in (config, engine, service):
            self.enterContext(patch.object(module, "HOME", self.home))

    def test_catalog_template_and_factory(self):
        self.assertEqual(set(catalog.ADAPTERS), KINDS | {"echo"})
        self.assertEqual(set(catalog.READ_ONLY_PROJECTS), READ_ONLY)
        template = tomllib.loads((config.BASE / "config.example.toml").read_text())
        kinds = {entry.get("backend", key) for key, entry in template["agents"].items()}
        self.assertEqual(kinds, TEMPLATE_KINDS | {"echo"})
        self.assertEqual(template["enabled"], [])
        for kind, spec in catalog.ADAPTERS.items():
            with self.subTest(kind=kind):
                ctx = Context(kind, self.project, self.base, "/synthetic", {})
                worker = catalog.create(ctx)
                self.assertIsInstance(worker, Backend)
                self.assertEqual(spec.worker, WORKERS[kind])
                self.assertEqual(type(worker).__name__, WORKERS[kind])
                self.assertIs(worker.ctx, ctx)
                self.assertEqual(spec.read_only, kind in READ_ONLY)
        with self.assertRaises(ValueError):
            catalog.create(
                Context("unknown", self.project, self.base, "/synthetic", {})
            )

    async def test_enabled_and_published_models_survive_selection(self):
        self.home.mkdir()
        path = self.home / "config.toml"
        template = (config.BASE / "config.example.toml").read_text()
        template = template.replace(
            '"~/AgentGateway-Playground"', json.dumps(str(self.project))
        )
        template = template.replace("enabled = []", 'enabled = ["echo-a"]')
        template = template.replace(
            "[agents.freehand]",
            '[agents.freehand]\nmodels = ["provider/first", "provider/second"]',
        )
        path.write_text(template)
        (self.home / "enabled.json").write_text('["pi"]')
        with patch.object(
            config,
            "resolve_command",
            side_effect=lambda kind, _: "" if kind == "echo" else "/synthetic",
        ):
            cfg = config.Config(path)
            self.assertEqual(cfg.enabled, {"pi"})
            original = cfg.profiles["freehand"]
            host = engine.Host(cfg, original, "test", {})
            try:
                await host.request(
                    None,
                    "config/batchWrite",
                    {
                        "edits": [
                            {"keyPath": "model", "value": "provider/second"},
                            {
                                "keyPath": "model_provider",
                                "value": original.model_provider,
                            },
                            {"keyPath": "service_tier", "value": None},
                        ]
                    },
                )
                self.assertEqual(host.profile.default, "provider/second")
                self.assertEqual(set(host.profile.models), set(original.models))
                with self.assertRaises(ValueError):
                    await host.request(
                        None,
                        "config/value/write",
                        {"keyPath": "model", "value": "unpublished"},
                    )
            finally:
                await host.close()
            reopened = engine.Host(cfg, original, "test", {})
            try:
                self.assertEqual(reopened.profile.default, "provider/second")
                self.assertEqual(set(reopened.profile.models), set(original.models))
            finally:
                await reopened.close()
            self.assertEqual(config.Config(path).enabled, {"pi"})
            self.assertEqual(path.read_text(), template)

    async def test_timing_is_allowlisted_and_contains_no_request_data(self):
        profile = config.Profile(
            "freehand",
            "freehand",
            "Synthetic",
            "/synthetic",
            self.project,
            ("model",),
            {},
        )
        cfg = SimpleNamespace(
            profiles={"freehand": profile}, limit=2, approval=1, idle=60
        )
        svc = service.Service(cfg)

        class FakeTransport:
            async def call(self, op, key, **kwargs):
                return {"accountKey": "0" * 20, "status": "connected"}

        svc.transport = FakeTransport()
        await svc.enable("freehand")
        host = svc.hosts["freehand"]
        try:
            turn = Turn(host, {"id": "thread"}, None, None, "private synthetic prompt")
            notices = []
            auth = BoundChatAuth(
                "https://example.invalid/v1/chat/completions",
                "model",
                "synthetic-key",
                notices.append,
            )
            req = Request(
                auth.route,
                data=b'{"model":"model","input":"private synthetic prompt"}',
                method="POST",
            )
            auth.https_request(req)
            auth.https_response(req, SimpleNamespace(status=200))
            auth.https_response(req, SimpleNamespace(status=429))
            with self.assertRaises(ValueError):
                auth.https_request(Request("https://example.invalid/other", data=b"{}"))
            self.assertEqual(
                notices,
                [
                    {"type": "timing", "stage": s}
                    for s in ("model/request", "model/headers", "model/rejected")
                ],
            )
            for event in notices:
                await turn.emit(event)
            await turn.emit({"type": "timing", "stage": "private synthetic prompt"})
            svc.timing("freehand", None, 1)
            self.assertEqual(
                [
                    (r["event"], r["durationMs"])
                    for r in svc.proc_events
                    if "durationMs" in r
                ],
                [
                    (s, r["durationMs"])
                    for s, r in zip(
                        ("model/request", "model/headers", "model/rejected"),
                        [r for r in svc.proc_events if "durationMs" in r],
                    )
                ],
            )
            rows = [r for r in svc.proc_events if "durationMs" in r]
            self.assertEqual(len(rows), 3)
            self.assertTrue(
                all(type(r["durationMs"]) is int and r["durationMs"] >= 0 for r in rows)
            )
            self.assertNotIn(
                "private synthetic prompt", json.dumps(list(svc.proc_events))
            )
            self.assertNotIn("synthetic-key", json.dumps(list(svc.proc_events)))
        finally:
            await host.close()

    async def test_listeners_receive_same_event_concurrently_in_order(self):
        profile = config.Profile("echo", "echo", "Echo", "", self.project, ("",), {})
        host = engine.Host(
            SimpleNamespace(limit=2, approval=1, idle=60), profile, "test", {}
        )
        entered = [asyncio.Event(), asyncio.Event()]
        release = asyncio.Event()
        seen = [[], []]

        def listener(index):
            async def receive(message):
                method = message["method"]
                seen[index].append(("start", method))
                if method == "first":
                    entered[index].set()
                    await release.wait()
                seen[index].append(("end", method))

            return receive

        for i in range(2):
            host.attach("thread", listener(i))

        async def publish():
            await host.notify("thread", "first")
            await host.notify("thread", "second")

        task = asyncio.create_task(publish())
        try:
            await asyncio.wait_for(asyncio.gather(*(e.wait() for e in entered)), 3)
            self.assertFalse(task.done())
            self.assertEqual(seen, [[("start", "first")], [("start", "first")]])
            release.set()
            await asyncio.wait_for(task, 3)
            expected = [
                ("start", "first"),
                ("end", "first"),
                ("start", "second"),
                ("end", "second"),
            ]
            self.assertEqual(seen, [expected, expected])
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            await host.close()
