"""Isolated model discovery, persistence and validation contracts."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agw import config, discovery, engine, service
from agw.backend import Backend, Context
from agw.models import Model


class CatalogCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.home = base / "gateway"
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(base), "AGW_HOME": str(self.home)})
        )
        self.enterContext(patch.object(config, "HOME", self.home))
        self.enterContext(patch.object(engine, "HOME", self.home))
        self.enterContext(patch.object(service, "HOME", self.home))
        self.cfg = SimpleNamespace(limit=2, approval=1, idle=60)
        self.entries = (
            Model("first", "First", "first", ("low", "high"), "low"),
            Model("second", "Second", "second", ("low", "high"), "high"),
        )

    def profile(self, key="alpha", **kwargs):
        return config.Profile(
            key,
            "claude",
            "Device",
            "/synthetic",
            self.root,
            kwargs.pop("models", ("",)),
            kwargs.pop("options", {}),
            discover_models=kwargs.pop("discover_models", True),
            **kwargs,
        )

    async def ask(self, host, method, **params):
        return await host.request(self.client, method, params)

    async def client(self, message):
        pass

    async def test_single_flight_restart_and_failed_refresh(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def probe(profile):
            entered.set()
            await release.wait()
            return self.entries

        with patch.object(discovery, "probe", side_effect=probe) as mocked:
            host = engine.Host(self.cfg, self.profile(), "test", {})
            try:
                host.discovery.start()
                tasks = [
                    asyncio.create_task(self.ask(host, method))
                    for method in (
                        "model/list",
                        "config/read",
                        "model/list",
                        "config/read",
                    )
                ]
                await asyncio.wait_for(entered.wait(), 3)
                self.assertEqual(mocked.await_count, 1)
                release.set()
                result = await asyncio.gather(*tasks)
                self.assertEqual(mocked.await_count, 1)
                self.assertEqual(result[1]["config"]["model"], "first")
                await self.ask(
                    host,
                    "config/batchWrite",
                    edits=[
                        {"keyPath": "model", "value": "second"},
                        {"keyPath": "model_reasoning_effort", "value": "low"},
                    ],
                )
                self.assertEqual(host.profile.default, "second")
                mocked.side_effect = RuntimeError("private synthetic failure")
                await host.discovery.ready(force=True)
                self.assertEqual(mocked.await_count, 2)
                self.assertEqual(host.profile.default, "second")
                self.assertEqual(host.default_effort, "low")
            finally:
                release.set()
                await host.close()
            mocked.side_effect = None
            mocked.return_value = self.entries
            reopened = engine.Host(self.cfg, self.profile(), "test", {})
            try:
                cfg = (await self.ask(reopened, "config/read"))["config"]
                self.assertEqual(cfg["model"], "second")
                self.assertEqual(cfg["model_reasoning_effort"], "low")
                self.assertEqual(mocked.await_count, 3)
            finally:
                await reopened.close()

    async def test_allowlist_disabled_discovery_and_host_isolation(self):
        with patch.object(discovery, "probe", new_callable=AsyncMock) as probe:
            hosts = [
                engine.Host(
                    self.cfg,
                    self.profile("alpha", models=("first", "second")),
                    "test",
                    {},
                ),
                engine.Host(
                    self.cfg, self.profile("beta", discover_models=False), "test", {}
                ),
            ]
            try:
                for host in hosts:
                    await self.ask(host, "model/list")
                probe.assert_not_awaited()
                await self.ask(
                    hosts[0], "config/value/write", keyPath="model", value="second"
                )
                self.assertEqual(hosts[0].profile.default, "second")
                self.assertNotEqual(hosts[1].profile.default, "second")
                self.assertNotEqual(hosts[0].preferences, hosts[1].preferences)
            finally:
                for host in hosts:
                    await host.close()

    async def test_legacy_placeholder_invalid_effort_and_capabilities(self):
        profile = self.profile(
            models=("first", "second"),
            options={
                "model_capabilities": {
                    "first": {"efforts": ["low", "high"], "default_effort": "low"}
                }
            },
        )
        host = engine.Host(self.cfg, profile, "test", {})
        try:
            started = await self.ask(host, "thread/start", model="claude/default")
            self.assertEqual(started["model"], "first")
            with self.assertRaises(ValueError):
                await self.ask(
                    host,
                    "config/batchWrite",
                    edits=[
                        {"keyPath": "model", "value": "second"},
                        {"keyPath": "model_reasoning_effort", "value": "high"},
                    ],
                )
            self.assertEqual(host.profile.default, "first")
            with self.assertRaises(ValueError):
                await self.ask(
                    host, "config/value/write", keyPath="model", value="missing"
                )
        finally:
            await host.close()
        for declaration in (
            {"first": {"efforts": ["not-a-level"]}},
            {"first": {"efforts": ["low", "low"]}},
            {"first": {"efforts": ["low"], "default_effort": "high"}},
            {"first": {"efforts": "high"}},
        ):
            with self.subTest(declaration=declaration):
                invalid = self.profile(
                    models=("first",), options={"model_capabilities": declaration}
                )
                with self.assertRaises(ValueError):
                    invalid.choice()
        for bad_id in ("--flag", "https://private.invalid", " leading", "line\nbreak"):
            with self.subTest(model_id=bad_id):
                with self.assertRaises(ValueError):
                    self.profile(models=(bad_id,)).choice()
        legacy = engine.Host(self.cfg, profile, "other", {})
        legacy.preferences.parent.mkdir(parents=True, exist_ok=True)
        legacy.preferences.write_text(
            json.dumps(
                {"model": "claude/default", "effort": "medium", "version": "old"}
            )
        )
        await legacy.close()
        reopened = engine.Host(self.cfg, profile, "other", {})
        try:
            self.assertEqual(reopened.profile.default, "first")
            self.assertEqual(reopened.default_effort, "low")
        finally:
            await reopened.close()

    async def test_auto_and_explicit_catalog_switch_native_arguments(self):
        profile = self.profile(models=("", "second"), discover_models=False)
        calls = []

        class Worker(Backend):
            async def run(self, prompt, emit, approve):
                calls.append(self.ctx.model)
                await emit({"type": "text", "delta": "synthetic"})

        with patch.object(config, "sandbox", return_value=()):
            host = engine.Host(self.cfg, profile, "test", {}, Worker)
            try:
                for choice in ("second", "claude/default"):
                    await self.ask(
                        host, "config/value/write", keyPath="model", value=choice
                    )
                    models = (await self.ask(host, "model/list"))["data"]
                    self.assertEqual(len({m["id"] for m in models}), len(models))
                    self.assertEqual(
                        [m["model"] for m in models if m["isDefault"]], [choice]
                    )
                    started = await self.ask(host, "thread/start", cwd=str(self.root))
                    key = started["thread"]["id"]
                    await self.ask(
                        host,
                        "turn/start",
                        threadId=key,
                        input=[{"type": "text", "text": "synthetic"}],
                    )
                    async with asyncio.timeout(3):
                        while host.active:
                            await asyncio.sleep(0.005)
                self.assertEqual(calls, ["second", ""])
            finally:
                await host.close()

    async def test_agy_public_listing_service_restart_and_failure(self):
        self.home.mkdir()
        base = self.root.parent
        cli = base / "agy"
        mode = base / "mode"
        mode.write_text("list")
        cli.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            "import sys\n"
            "mode = Path(__file__).with_name('mode').read_text()\n"
            "if mode == 'list':\n"
            " print('gemini-synthetic-low\\tGemini Synthetic (low)')\n"
            " print('gemini-synthetic-high\\tGemini Synthetic (high)')\n"
            " print('fixed-synthetic\\tFixed Synthetic')\n"
            "elif mode == 'fail': sys.exit(1)\n"
        )
        cli.chmod(0o755)
        path = self.home / "config.toml"
        path.write_text(
            f"root = {json.dumps(str(self.root))}\n"
            'enabled = ["alpha"]\n'
            '[agents.alpha]\nbackend = "antigravity"\n'
        )
        if sys.platform == "linux":
            # Run the synthetic catalog CLI read-only and offline. The Darwin
            # policy built by discovery cannot be executed on this host.
            output = discovery.output_of

            async def linux_output(ctx, args):
                prefix = (
                    "/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
                    "--die-with-parent", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
                    "--symlink", "usr/lib64", "/lib64", "--ro-bind", str(base), str(base),
                    "--ro-bind", str(Path(sys.executable).resolve()), sys.executable,
                    "--dev", "/dev", "--proc", "/proc", "--",
                )
                return await output(replace(ctx, prefix=prefix), args)

            self.enterContext(patch.object(discovery, "output_of", linux_output))
        with (
            patch.object(config, "resolve_command", return_value=str(cli)),
            patch.object(
                config,
                "sandbox",
                return_value=(
                    "/usr/bin/sandbox-exec",
                    "-p",
                    "(version 1)(allow default)(deny network*)",
                ),
            ),
        ):
            cfg = config.Config(path)
            svc = service.Service(cfg)
            host = engine.Host(cfg, cfg.profiles["alpha"], "test", {})
            svc.hosts["alpha"] = host
            try:
                listing = await self.ask(host, "model/list")
                local = await svc.control({"op": "models", "host": "alpha"})
                read = (await self.ask(host, "config/read"))["config"]
                self.assertEqual(local["data"], listing["data"])
                self.assertEqual(local["model"], read["model"])
                self.assertEqual(local["source"], "native")
                self.assertEqual(local["refreshStatus"], "ok")
                self.assertGreaterEqual(local["refreshDurationMs"], 0)
                models = {m["model"]: m for m in listing["data"]}
                self.assertEqual(set(models), {"gemini-synthetic", "fixed-synthetic"})
                self.assertEqual(
                    [
                        x["reasoningEffort"]
                        for x in models["gemini-synthetic"]["supportedReasoningEfforts"]
                    ],
                    ["low", "high"],
                )
                await self.ask(
                    host,
                    "config/batchWrite",
                    edits=[
                        {"keyPath": "model", "value": "gemini-synthetic"},
                        {"keyPath": "model_reasoning_effort", "value": "high"},
                    ],
                )
                self.assertEqual(
                    host.profile.route(
                        {"model": "gemini-synthetic", "_effort": "high"}
                    ),
                    ("gemini-synthetic-high", None),
                )
                mode.write_text("fail")
                refreshed = await svc.control(
                    {"op": "models", "host": "alpha", "refresh": True}
                )
                self.assertEqual(refreshed["model"], "gemini-synthetic")
                self.assertEqual(refreshed["effort"], "high")
                self.assertEqual(refreshed["source"], "native")
                self.assertEqual(refreshed["refreshStatus"], "empty")
                self.assertGreaterEqual(refreshed["refreshDurationMs"], 0)
            finally:
                await host.close()
            reopened = engine.Host(cfg, cfg.profiles["alpha"], "test", {})
            try:
                failed = (await self.ask(reopened, "config/read"))["config"]
                self.assertEqual(failed["model"], "antigravity/default")
                mode.write_text("list")
                await reopened.discovery.ready(force=True)
                restored = (await self.ask(reopened, "config/read"))["config"]
                self.assertEqual(restored["model"], "gemini-synthetic")
                self.assertEqual(restored["model_reasoning_effort"], "high")
            finally:
                await reopened.close()
            mode.write_text("empty")
            empty_profile = replace(cfg.profiles["alpha"], key="empty")
            empty = engine.Host(cfg, empty_profile, "test", {})
            try:
                result = await self.ask(empty, "model/list")
                self.assertEqual(
                    [m["model"] for m in result["data"]], ["antigravity/default"]
                )
                self.assertEqual(empty.discovery.source, "automatic")
            finally:
                await empty.close()

    async def test_empty_and_cancelled_native_probe_leave_no_child(self):
        base = self.root.parent
        cli = base / "probe"
        started, orphan = base / "started", base / "orphan"
        child_code = f"import time; from pathlib import Path; time.sleep(1); Path({str(orphan)!r}).touch()"
        cli.write_text(
            f"#!{sys.executable}\n"
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            "if len(sys.argv) > 1:\n"
            f" subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
            f" Path({str(started)!r}).touch()\n"
            " time.sleep(30)\n"
        )
        cli.chmod(0o755)
        ctx = Context(
            "antigravity", self.root, base, str(cli), {"PATH": os.environ["PATH"]}
        )
        self.assertEqual(await discovery.output_of(ctx, (str(cli),)), "")
        task = asyncio.create_task(discovery.output_of(ctx, (str(cli), "models")))
        async with asyncio.timeout(3):
            while not started.exists():
                await asyncio.sleep(0.01)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(task, 0.05)
        await asyncio.sleep(1.2)
        self.assertFalse(orphan.exists(), "Probe descendant survived cancellation")

    async def test_picker_wait_timeout_keeps_shared_probe_and_updates(self):
        entered, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def probe(profile):
            entered.set()
            try:
                await release.wait()
                return self.entries
            finally:
                finished.set()

        with (
            patch.object(discovery, "PROBE_TIMEOUT", 1),
            patch.object(discovery, "PICKER_WAIT", 0.03),
            patch.object(discovery, "RETRY_DELAY", 0.05),
            patch.object(discovery, "probe", side_effect=probe) as mocked,
        ):
            host = engine.Host(self.cfg, self.profile(), "test", {})
            try:
                host.discovery.start()
                await asyncio.wait_for(entered.wait(), 1)
                listing, cfg = await asyncio.wait_for(
                    asyncio.gather(
                        self.ask(host, "model/list"), self.ask(host, "config/read")
                    ),
                    1,
                )
                self.assertEqual(cfg["config"]["model"], "claude/default")
                self.assertTrue(listing["data"])
                self.assertFalse(finished.is_set())
                self.assertEqual(mocked.await_count, 1)
                # The initial picker budget has already been spent.
                await asyncio.wait_for(self.ask(host, "config/read"), 0.2)
                release.set()
                await asyncio.wait_for(finished.wait(), 1)
                await asyncio.wait_for(asyncio.shield(host.discovery.task), 1)
                cfg = (await self.ask(host, "config/read"))["config"]
                listing = (await self.ask(host, "model/list"))["data"]
                self.assertEqual(cfg["model"], "first")
                self.assertEqual(
                    [m["model"] for m in listing if m["isDefault"]], ["first"]
                )
                self.assertEqual(mocked.await_count, 1)
            finally:
                release.set()
                await host.close()

    async def test_initial_timeout_retries_once_and_close_cancels_retry(self):
        retry_entered, release = asyncio.Event(), asyncio.Event()
        count = 0

        async def probe(profile):
            nonlocal count
            count += 1
            if count == 1:
                await asyncio.Event().wait()
            retry_entered.set()
            await release.wait()
            return self.entries

        with (
            patch.object(discovery, "PROBE_TIMEOUT", 0.2),
            patch.object(discovery, "PICKER_WAIT", 0.02),
            patch.object(discovery, "RETRY_DELAY", 0.03),
            patch.object(discovery, "probe", side_effect=probe),
        ):
            host = engine.Host(self.cfg, self.profile(), "test", {})
            try:
                host.discovery.start()
                await asyncio.wait_for(retry_entered.wait(), 2)
                await asyncio.gather(
                    self.ask(host, "model/list"), self.ask(host, "config/read")
                )
                self.assertEqual(count, 2)
                release.set()
                await asyncio.wait_for(asyncio.shield(host.discovery.task), 1)
                self.assertEqual(
                    (await self.ask(host, "config/read"))["config"]["model"], "first"
                )
                await asyncio.sleep(0.1)
                self.assertEqual(count, 2)
            finally:
                release.set()
                await host.close()

        timed_out = asyncio.Event()
        attempts = 0

        async def timeout(profile):
            nonlocal attempts
            attempts += 1
            timed_out.set()
            raise TimeoutError()

        with (
            patch.object(discovery, "PROBE_TIMEOUT", 0.2),
            patch.object(discovery, "PICKER_WAIT", 0.02),
            patch.object(discovery, "RETRY_DELAY", 0.15),
            patch.object(discovery, "probe", side_effect=timeout),
        ):
            host = engine.Host(self.cfg, self.profile("other"), "test", {})
            host.discovery.start()
            await asyncio.wait_for(timed_out.wait(), 1)
            await host.close()
            await asyncio.sleep(0.2)
            self.assertEqual(attempts, 1)

        attempts = 0
        with (
            patch.object(discovery, "PROBE_TIMEOUT", 0.2),
            patch.object(discovery, "PICKER_WAIT", 0.02),
            patch.object(discovery, "RETRY_DELAY", 0.03),
            patch.object(discovery, "probe", side_effect=timeout),
        ):
            host = engine.Host(self.cfg, self.profile("twice"), "test", {})
            try:
                host.discovery.start()
                async with asyncio.timeout(2):
                    while attempts < 2:
                        await asyncio.sleep(0.01)
                await asyncio.sleep(0.1)
                self.assertEqual(attempts, 2)
                self.assertEqual(host.discovery.outcome, "timeout")
            finally:
                await host.close()
