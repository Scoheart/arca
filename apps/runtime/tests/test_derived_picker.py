"""Exercise a discovered picker through Host and the native, loopback-only CLI."""

import asyncio
import contextlib
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from aiohttp import web

from agw import cli_backends, config, engine

if __package__:
    from .test_antigravity_local import GeminiStub
else:
    from test_antigravity_local import GeminiStub


CATALOG = """gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-low\tGemini 4 Neon (Low)
claude-opus-5-5-low\tClaude Opus 5.5 (Low)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
gemini-pro-orchestrator\tGemini Pro Orchestrator
"""


class DerivedParserTests(unittest.TestCase):
    def test_ansi_and_matching_variants_only(self):
        from agw.discovery import parse_agy

        rows = parse_agy(
            "\x1b[32mgemini-4-neon-low\tGemini 4 Neon (Low)\x1b[0m\r\n"
            "gemini-4-neon-high\tGemini 4 Neon (High)\n"
            "gemini-pro-orchestrator\tGemini Pro Orchestrator\n"
            "gemini-other-low\tGemini Other (High)\n"
        )
        self.assertEqual(
            [m.id for m in rows],
            ["gemini-4-neon", "gemini-pro-orchestrator", "gemini-other-low"],
        )
        self.assertEqual(rows[0].route("low"), ("gemini-4-neon-low", None))
        self.assertEqual(rows[0].route("high"), ("gemini-4-neon-high", None))
        self.assertFalse(rows[1].efforts)
        self.assertFalse(rows[2].efforts)

    def test_diagnostics_and_secret_shaped_rows_are_not_published(self):
        from agw.discovery import parse_agy

        rows = parse_agy(
            "Warning: private diagnostic\n"
            "https://example.invalid/?token=synthetic\n"
            "/Users/example/private\tPrivate\n"
            "sk-synthetic-secret\tSecret\n"
            "gemini-test\thttps://example.invalid/private\n"
            "gemini-other\tsk-synthetic-secret\n"
            "gemini-valid\tGemini Valid\n"
        )
        self.assertEqual(
            [(m.id, m.name) for m in rows], [("gemini-valid", "Gemini Valid")]
        )
        self.assertEqual(parse_agy(""), ())


class DerivedDiscoveryFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_probe_error_is_not_published_or_printed(self):
        from agw import discovery

        profile = SimpleNamespace(
            kind="antigravity",
            models=("",),
            discovered=(),
            discover_models=True,
            choice=lambda: SimpleNamespace(native=""),
        )
        published = []

        async def failing_probe(_):
            raise RuntimeError("synthetic private diagnostic")

        output = io.StringIO()
        with (
            patch.object(discovery, "probe", failing_probe),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            catalog = discovery.ModelDiscovery(profile, published.append)
            await catalog.ready()
            await catalog.close()
        self.assertEqual(published, [])
        self.assertEqual(catalog.source, "automatic")
        self.assertEqual(output.getvalue(), "")


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("agy"), "macOS and agy required"
)
class DerivedPickerTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_cross_model_resume_uses_selected_model(self):
        from agw.discovery import parse_agy

        # Native IDs from the CLI's published model listing. The endpoint is
        # synthetic and loopback-only. No account or provider is contacted.
        models = parse_agy(
            "gemini-4-neon-low\tGemini Neon (Low)\n"
            "gemini-4-neon-high\tGemini Neon (High)\n"
            "gemini-4-carbon-low\tGemini Carbon (Low)\n"
            "gemini-4-carbon-high\tGemini Carbon (High)\n"
        )
        with tempfile.TemporaryDirectory(
            prefix="agw-picker-switch-", dir="/tmp"
        ) as temp:
            base = Path(temp).resolve()
            root = base / "project"
            root.mkdir()
            home = base / "gateway"
            with (
                patch.object(config, "HOME", home),
                patch.object(engine, "HOME", home),
                patch.dict(os.environ, {"AGW_HOME": str(home)}),
            ):
                stub = GeminiStub()
                upstream = []

                async def handle(request):
                    if request.method == "POST":
                        body = await request.json()
                        upstream.append(
                            (
                                unquote(request.path),
                                body.get("model"),
                                body.get("generationConfig", {})
                                .get("thinkingConfig", {})
                                .get("thinkingLevel"),
                            )
                        )
                    return await stub.generate(request)

                app = web.Application()
                app.router.add_route("*", "/{tail:.*}", handle)
                runner = web.AppRunner(app, access_log=None)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                port = site._server.sockets[0].getsockname()[1]
                profile = config.Profile(
                    "antigravity",
                    "antigravity",
                    "Antigravity",
                    shutil.which("agy"),
                    root,
                    ("",),
                    {},
                    discovered=models,
                )

                def factory(ctx):
                    stub.configure(ctx, port)
                    return cli_backends.create(ctx)

                cfg = SimpleNamespace(limit=2, approval=5, idle=60)
                host = engine.Host(cfg, profile, "test", {}, factory)

                async def client(message):
                    pass

                async def ask(method, **params):
                    return await host.request(client, method, params)

                async def send(key, text):
                    await ask(
                        "turn/start",
                        threadId=key,
                        input=[{"type": "text", "text": text}],
                    )
                    async with asyncio.timeout(25):
                        while key in host.active:
                            await asyncio.sleep(0.01)
                    self.assertEqual(host.store.turns(key)[-1]["status"], "completed")

                async def pick(model, effort):
                    await ask(
                        "config/batchWrite",
                        reloadUserConfig=True,
                        edits=[
                            {"keyPath": key, "value": value, "mergeStrategy": "replace"}
                            for key, value in (
                                ("approval_policy", "on-request"),
                                ("sandbox_mode", "danger-full-access"),
                                ("model", model),
                                ("model_reasoning_effort", effort),
                            )
                        ],
                    )
                    settings = (await ask("config/read"))["config"]
                    self.assertEqual(settings["model"], model)
                    self.assertEqual(settings["model_reasoning_effort"], effort)
                    self.assertEqual(settings["approval_policy"], "on-request")
                    self.assertIsNone(settings["sandbox_mode"])

                try:
                    await pick("gemini-4-neon", "low")
                    key = (await ask("thread/start"))["thread"]["id"]
                    await send(key, "reply-marker-one")
                    old = host.engines[key]
                    session = old.ctx.session_id
                    self.assertTrue(session)
                    await pick("gemini-4-carbon", "high")
                    await ask(
                        "thread/settings/update",
                        threadId=key,
                        model="gemini-4-carbon",
                        effort="high",
                    )
                    await send(key, "reply-marker-two")
                    new = host.engines[key]
                    self.assertIsNot(old, new)
                    self.assertEqual(new.ctx.session_id, session)
                    self.assertEqual(len(upstream), 2)
                    self.assertEqual(stub.requests[1][:2], (True, True))
                    self.assertEqual([row[2] for row in upstream], ["LOW", "HIGH"])
                    # A model can be supplied in the URL or request body.
                    for row, expected in zip(
                        upstream, ("gemini-4-neon", "gemini-4-carbon")
                    ):
                        self.assertIn(expected, row[0] + " " + str(row[1]))
                finally:
                    await host.close()
                    await runner.cleanup()

    async def test_native_variant_and_resume(self):
        from agw.discovery import parse_agy

        models = parse_agy(CATALOG)
        with tempfile.TemporaryDirectory(prefix="agw-picker-") as temp:
            base = Path(temp).resolve()
            root = base / "project"
            root.mkdir()
            home = base / "gateway"
            with (
                patch.object(config, "HOME", home),
                patch.object(engine, "HOME", home),
                patch.dict(os.environ, {"AGW_HOME": str(home)}),
            ):
                stub = GeminiStub()
                levels = []

                async def handle(request):
                    if request.method == "POST":
                        body = await request.json()
                        levels.append(
                            body.get("generationConfig", {})
                            .get("thinkingConfig", {})
                            .get("thinkingLevel")
                        )
                    return await stub.generate(request)

                app = web.Application()
                app.router.add_route("*", "/{tail:.*}", handle)
                runner = web.AppRunner(app, access_log=None)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                port = site._server.sockets[0].getsockname()[1]
                profile = config.Profile(
                    "antigravity",
                    "antigravity",
                    "Antigravity",
                    shutil.which("agy"),
                    root,
                    ("",),
                    {},
                    discovered=models,
                )

                def factory(ctx):
                    stub.configure(ctx, port)
                    return cli_backends.create(ctx)

                cfg = SimpleNamespace(limit=2, approval=5, idle=60)
                host = engine.Host(cfg, profile, "test", {}, factory)
                events = []

                async def client(message):
                    events.append(message)

                async def ask(method, **params):
                    return await host.request(client, method, params)

                async def send(key, text):
                    response = await ask(
                        "turn/start",
                        threadId=key,
                        input=[{"type": "text", "text": text}],
                    )
                    async with asyncio.timeout(25):
                        while key in host.active:
                            await asyncio.sleep(0.01)
                    turn = host.store.turns(key)[-1]
                    self.assertEqual(turn["status"], "completed")
                    return response["turn"]["id"]

                try:
                    listing = (await ask("model/list"))["data"]
                    by_id = {m["model"]: m for m in listing}
                    self.assertEqual(
                        set(by_id),
                        {"gemini-4-neon", "claude-opus-5-5", "gemini-pro-orchestrator"},
                    )
                    neon = by_id["gemini-4-neon"]
                    self.assertEqual(neon["displayName"], "Gemini 4 Neon")
                    self.assertEqual(
                        {
                            e["reasoningEffort"]
                            for e in neon["supportedReasoningEfforts"]
                        },
                        {"low", "high"},
                    )
                    self.assertEqual(
                        by_id["gemini-pro-orchestrator"]["supportedReasoningEfforts"],
                        [],
                    )
                    await ask(
                        "config/batchWrite",
                        edits=[
                            {"keyPath": "model_reasoning_effort", "value": "low"},
                            {"keyPath": "model", "value": "gemini-4-neon"},
                        ],
                    )
                    settings = (await ask("config/read"))["config"]
                    self.assertEqual(settings["model"], "gemini-4-neon")
                    self.assertEqual(settings["model_reasoning_effort"], "low")
                    started = await ask("thread/start")
                    key = started["thread"]["id"]
                    self.assertEqual(started["reasoningEffort"], "low")
                    await send(key, "reply-marker-one")
                    await ask("thread/settings/update", threadId=key, effort="high")
                    await send(key, "reply-marker-two")
                    self.assertEqual(levels, ["LOW", "HIGH"])
                    self.assertTrue(stub.requests[1][0])
                    self.assertEqual(
                        (await ask("config/read"))["config"]["model_reasoning_effort"],
                        "low",
                    )
                    await host.close()
                    host = engine.Host(cfg, profile, "test", {}, factory)
                    resumed = await ask("thread/resume", threadId=key)
                    self.assertEqual(resumed["reasoningEffort"], "high")
                    self.assertEqual(len(resumed["thread"]["turns"]), 2)
                    for message in ("reply-marker-one", "reply-marker-two"):
                        deltas = [
                            e["params"]["delta"]
                            for e in events
                            if e.get("method") == "item/agentMessage/delta"
                        ]
                        self.assertEqual(sum(d.count(message) for d in deltas), 1)
                finally:
                    await host.close()
                    await runner.cleanup()
