"""Synthetic model cooldown, scoped routing and diagnostic contracts."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import Request

from agw import backend, config, engine, service
from agw.backend import Backend, Context, ModelRequestError
from agw.freehand_worker import BoundChatAuth, classify_limit
from agw.journal import Journal
from agw.native import freehand_options


class CooldownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agw-cooldown-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        home, project = root / "gateway", root / "project"
        project.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(root), AGW_HOME=str(home)))
        for mod in (config, engine, service):
            self.enterContext(patch.object(mod, "HOME", home))
        self.clock = 1000.0
        self.enterContext(
            patch.object(backend, "time", SimpleNamespace(monotonic=lambda: self.clock))
        )
        self.calls = []
        self.prepares = []
        self.created = []
        self.closed = []
        self.fail_next = False
        test = self

        class Worker(Backend):
            def __init__(self, ctx):
                super().__init__(ctx)
                test.created.append(self)

            async def prepare(self, emit):
                test.prepares.append(self)

            async def run(self, prompt, emit, approve):
                test.calls.append(self)
                if test.fail_next:
                    test.fail_next = False
                    raise ModelRequestError(429, "credential_rate_limit", 60)
                await emit({"type": "session", "id": "synthetic-session"})
                await emit({"type": "text", "delta": "synthetic answer"})

            async def close(self):
                test.closed.append(self)

        cfg = SimpleNamespace(profiles={}, limit=4, approval=1, idle=60)
        self.hosts = []
        self.services = []
        for name in ("first", "second"):
            profile = config.Profile(
                name, "echo", "Synthetic", "", project, ("model-a", "model-b"), {}
            )
            cfg.profiles[name] = profile
            svc = service.Service(cfg)
            host = engine.Host(cfg, profile, "test", {}, Worker)
            host.on_timing = svc.timing
            host.on_turn_finished = svc.turn_finished
            self.hosts.append(host)
            self.services.append(svc)
        self.messages = []

    async def asyncTearDown(self):
        for host in self.hosts:
            await host.close()

    async def connection(self, message):
        self.messages.append(message)

    async def thread(self, host, model="model-a"):
        reply = await host.request(self.connection, "thread/start", {"model": model})
        return reply["thread"]["id"]

    async def send(self, host, key, ident):
        result = await host.request(
            self.connection,
            "turn/start",
            {
                "threadId": key,
                "clientUserMessageId": ident,
                "input": [{"type": "text", "text": "private synthetic marker"}],
            },
        )
        async with asyncio.timeout(3):
            while key in host.active:
                await asyncio.sleep(0.001)
        return result["turn"]["id"], host.store.turns(key)[-1]

    async def test_cooldown_scoped_without_retry_or_extension(self):
        first, second = self.hosts
        failing = await self.thread(first)
        blocked = await self.thread(first)
        other_model = await self.thread(first, "model-b")
        other_host = await self.thread(second)
        self.fail_next = True
        original_id, failed = await self.send(first, failing, "first-submission")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("1Password", failed["error"]["message"])
        self.assertIn("60 秒", failed["error"]["message"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.created), 1)
        self.clock += 30
        _, paused = await self.send(first, blocked, "blocked-submission")
        self.assertEqual(paused["status"], "failed")
        self.assertIn("30 秒", paused["error"]["message"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.prepares), 1)
        self.clock += 29
        _, paused = await self.send(first, blocked, "blocked-again")
        self.assertIn("1 秒", paused["error"]["message"])
        self.assertEqual(len(self.calls), 1)
        # A replay of the original submission returns its durable turn.
        replay_id, _ = await self.send(first, failing, "first-submission")
        self.assertEqual(replay_id, original_id)
        self.assertEqual(len(first.store.turns(failing)), 1)
        self.assertEqual(len(self.calls), 1)
        _, other = await self.send(first, other_model, "other-model")
        _, other2 = await self.send(second, other_host, "other-host")
        self.assertEqual(
            (other["status"], other2["status"]), ("completed", "completed")
        )
        self.assertEqual(len(self.calls), 3)
        self.clock += 2
        _, recovered = await self.send(first, blocked, "after-deadline")
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(len(self.calls), 4)

    async def test_warm_worker_not_started_during_cooldown(self):
        host = self.hosts[0]
        warm, failing = await self.thread(host), await self.thread(host)
        await self.send(host, warm, "warm")
        warm_worker = host.engines[warm]
        self.fail_next = True
        await self.send(host, failing, "fail")
        calls, prepares, created = (
            len(self.calls),
            len(self.prepares),
            len(self.created),
        )
        self.clock += 10
        _, result = await self.send(host, warm, "blocked")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(
            (len(self.calls), len(self.prepares), len(self.created)),
            (calls, prepares, created),
        )
        # A cooldown does not need to dispose an unrelated existing warm session.
        self.assertNotIn(warm_worker, self.closed)

    async def test_service_projects_only_safe_failure_diagnostics(self):
        host, svc = self.hosts[0], self.services[0]
        key = await self.thread(host)
        self.fail_next = True
        await self.send(host, key, "diagnostic")
        row = next(
            r for r in reversed(svc.proc_events) if r["event"] == "worker/completed"
        )
        self.assertEqual(row["httpStatus"], 429)
        self.assertEqual(row["retryAfterSec"], 60)
        self.assertEqual(row["reason"], "Credential service rate limited")
        journal = Journal(Path("/nonexistent-synthetic-directory"), {"first": None})
        dirty = dict(
            row, prompt="private synthetic marker", rawError="private synthetic marker"
        )
        dirty["timingsMs"] = {
            "model/request": 5,
            "model/cooldown": 6,
            "private synthetic marker": 8,
            "worker/ready": True,
        }
        dirty["retryAfterSec"] = "private synthetic marker"
        safe = journal.project(dirty, int(time.time() * 1000))
        self.assertNotIn("private synthetic marker", json.dumps(safe))
        self.assertEqual(safe["timingsMs"], {"model/request": 5, "model/cooldown": 6})
        self.assertNotIn("retryAfterSec", safe)
        dirty["httpStatus"] = 401
        self.assertNotIn("httpStatus", journal.project(dirty, int(time.time() * 1000)))

    async def test_restore_filters_untrusted_nested_diagnostics(self):
        home = self.hosts[0].preferences.parent / "synthetic-journal"
        home.mkdir(mode=0o700, parents=True)
        now = int(time.time() * 1000)
        dirty = {
            "atMs": now,
            "agent": "first",
            "event": "worker/completed",
            "outcome": "failed",
            "reason": "private synthetic marker",
            "httpStatus": 429,
            "retryAfterSec": 60,
            "timingsMs": {
                "model/request": 15,
                "model/rejected": 30,
                "private synthetic marker": 42,
                "worker/ready": -1,
            },
            "prompt": "private synthetic marker",
            "credentials": "private synthetic marker",
        }
        path = home / "events.json"
        path.write_text(json.dumps([dirty]))
        path.chmod(0o600)
        restored = list(Journal(home, {"first": None}).rows)
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["httpStatus"], 429)
        self.assertEqual(restored[0]["retryAfterSec"], 60)
        self.assertEqual(
            restored[0]["timingsMs"], {"model/request": 15, "model/rejected": 30}
        )
        self.assertNotIn("private synthetic marker", json.dumps(restored))


class RouteAndClassificationTests(unittest.TestCase):
    def test_public_responses_route_is_exact_and_never_sent(self):
        base = "https://ai-gateway.scoheart.com/api/model/v1"
        ctx = Context(
            "freehand",
            Path("/tmp"),
            Path("/tmp"),
            "/synthetic",
            {},
            model="openai/gpt-6-luna",
            options={
                "provider": "openai-responses",
                "api_base": base,
                "_agw_host_id": "freehand-local",
                "_effort": "medium",
            },
        )
        with patch("agw.native.gateway_profile", return_value=("new-profile", "provider", "openai-responses", ctx.model, {}, {})):
            opts = freehand_options(ctx)
        self.assertEqual(opts["api_base"] + "/responses", base + "/responses")
        handler = BoundChatAuth(base + "/responses", ctx.model, "synthetic-key")

        def request(url, model=ctx.model):
            return Request(
                url, data=json.dumps({"model": model}).encode(), method="POST"
            )

        accepted = handler.https_request(request(base + "/responses"))
        self.assertTrue(accepted.has_header("Authorization"))
        for url, model in (
            (base + "/chat/completions", ctx.model),
            (base + "/responses?unexpected=1", ctx.model),
            ("https://other.invalid/api/model/v1/responses", ctx.model),
            (base + "/responses", "other-model"),
        ):
            with self.assertRaises(ValueError):
                handler.https_request(request(url, model))
        with self.assertRaises(ValueError):
            handler.http_request(request("http://127.0.0.1/responses"))

    def test_rate_limit_classification_does_not_forward_body(self):
        body = json.dumps(
            {
                "error": {
                    "code": "credential_rate_limit",
                    "message": "private synthetic marker",
                }
            }
        )
        self.assertEqual(
            classify_limit(body, None), ("credential_rate_limit", 60, False)
        )
        self.assertEqual(
            classify_limit('{"error":{"code":"insufficient_quota"}}', None),
            ("quota", None, False),
        )
        self.assertEqual(
            classify_limit('{"error":{"code":"rate_limit_exceeded"}}', 2),
            ("rate_limit", 2, True),
        )
        self.assertEqual(
            classify_limit('{"error":{"code":"credential_rate_limit"}}', 2),
            ("credential_rate_limit", 2, False),
        )


if __name__ == "__main__":
    unittest.main()
