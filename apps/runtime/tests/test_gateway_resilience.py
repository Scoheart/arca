"""Local protocol ordering and first-submission regression checks."""

import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import config, engine, service
from agw.backend import Backend


class Connection:
    def __init__(self):
        self.messages = []
        self.block_id = None
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.drop = False
        self.blocked_message = None

    async def __call__(self, message):
        if "id" in message and message["id"] == self.block_id:
            self.blocked_message = json.loads(json.dumps(message))
            self.entered.set()
            await self.release.wait()
            if self.drop:
                raise OSError("synthetic disconnect")
        self.messages.append(json.loads(json.dumps(message)))

    def response(self, ident):
        return next(m for m in self.messages if m.get("id") == ident)


class ResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = self.root / "gateway"
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(self.root), "AGW_HOME": str(home)})
        )
        self.enterContext(patch.object(config, "HOME", home))
        self.enterContext(patch.object(engine, "HOME", home))
        self.enterContext(patch.object(config, "sandbox", return_value=()))
        self.profile = config.Profile(
            "freehand",
            "freehand",
            "Freehand",
            "/unused",
            self.root,
            ("openai/gpt-6-luna",),
            {
                "provider": "openai-responses",
                "api_base": "https://ai-gateway.scoheart.com/api/model/v1",
                "model_display_name": "GPT-6 Luna",
            },
        )
        self.calls = []
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        calls, started, finish = self.calls, self.started, self.finish

        class FakeBackend(Backend):
            async def run(self, prompt, emit, approve):
                calls.append((self.ctx.model, self.ctx.options.get("_effort")))
                started.set()
                await finish.wait()
                await emit({"type": "text", "delta": "ok"})

        self.host = engine.Host(
            SimpleNamespace(limit=5, approval=1, idle=60),
            self.profile,
            "test",
            {},
            FakeBackend,
        )
        self.conn = Connection()
        self.seq = 0

    async def asyncTearDown(self):
        self.finish.set()
        await self.host.close()

    async def rpc(self, method, params=None, conn=None):
        conn = conn or self.conn
        self.seq += 1
        ident = self.seq
        await self.host.handle(
            conn, {"id": ident, "method": method, "params": params or {}}
        )
        return conn.response(ident)

    async def idle(self):
        self.finish.set()
        async with asyncio.timeout(3):
            while self.host.active:
                await asyncio.sleep(0.01)

    async def test_reply_precedes_start_notifications(self):
        reply = await self.rpc("thread/start")
        key = reply["result"]["thread"]["id"]
        self.assertEqual(self.conn.messages[0]["id"], reply["id"])
        self.assertEqual(self.conn.messages[1]["method"], "thread/started")
        self.conn.messages.clear()
        reply = await self.rpc(
            "turn/start",
            {
                "threadId": key,
                "input": [{"type": "text", "text": "synthetic"}],
                "clientUserMessageId": "one",
            },
        )
        await asyncio.wait_for(self.started.wait(), 3)
        self.assertEqual(self.conn.messages[0]["id"], reply["id"])
        await self.idle()
        await self.until(
            lambda: any(m.get("method") == "turn/completed" for m in self.conn.messages)
        )
        sequence = []
        for message in self.conn.messages:
            method = message.get("method")
            params = message.get("params", {})
            if method == "thread/status/changed":
                status = params["status"]
                sequence.append(("status", status["type"]))
            elif method in ("item/started", "item/completed"):
                sequence.append((method, params["item"]["type"]))
            elif method:
                sequence.append((method,))
            else:
                sequence.append(("reply",))
        self.assertEqual(
            sequence,
            [
                ("reply",),
                ("status", "active"),
                ("turn/started",),
                ("item/started", "userMessage"),
                ("item/completed", "userMessage"),
                ("item/started", "agentMessage"),
                ("item/agentMessage/delta",),
                ("item/completed", "agentMessage"),
                ("status", "idle"),
                ("turn/completed",),
            ],
        )
        self.assertEqual(len(self.calls), 1)

    async def test_progress_only_or_silent_worker_fails(self):
        for progress in (False, True):
            with self.subTest(progress=progress):

                class EmptyBackend(Backend):
                    async def run(self, prompt, emit, approve):
                        if progress:
                            await emit({"type": "progress", "text": "private-progress"})

                self.host.factory = EmptyBackend
                key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
                self.conn.messages.clear()
                await self.rpc(
                    "turn/start",
                    {"threadId": key, "input": [{"type": "text", "text": "synthetic"}]},
                )
                await self.until(
                    lambda: any(
                        m.get("method") == "turn/completed" for m in self.conn.messages
                    )
                )
                errors = [
                    m["params"]
                    for m in self.conn.messages
                    if m.get("method") == "error"
                ]
                self.assertTrue(errors)
                self.assertTrue(all(e["willRetry"] is False for e in errors))
                completed = next(
                    m["params"]["turn"]
                    for m in self.conn.messages
                    if m.get("method") == "turn/completed"
                )
                self.assertEqual(completed["status"], "failed")
                self.assertEqual(self.host.store.turns(key)[0]["status"], "failed")
                self.assertFalse(
                    any(
                        m.get("method") == "item/agentMessage/delta"
                        for m in self.conn.messages
                    )
                )
                self.assertNotIn("private-progress", json.dumps(self.conn.messages))
                self.assertNotIn(key, self.host.active)

    async def test_silent_worker_timeout_releases_without_replay(self):
        self.host.cfg.worker_silence = 0.1
        runs = []
        cancelled = asyncio.Event()

        class StuckBackend(Backend):
            async def run(self, prompt, emit, approve):
                runs.append(True)
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

        self.host.factory = StuckBackend
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        params = {
            "threadId": key,
            "clientUserMessageId": "timeout-once",
            "input": [{"type": "text", "text": "synthetic"}],
        }
        first = (await self.rpc("turn/start", params))["result"]["turn"]["id"]
        await self.until(
            lambda: any(m.get("method") == "turn/completed" for m in self.conn.messages)
        )
        self.assertTrue(cancelled.is_set())
        completed = next(
            m["params"]["turn"]
            for m in self.conn.messages
            if m.get("method") == "turn/completed"
        )
        self.assertEqual(completed["status"], "failed")
        self.assertTrue(
            any(
                m.get("method") == "error" and m["params"]["willRetry"] is False
                for m in self.conn.messages
            )
        )
        self.assertNotIn(key, self.host.active)
        self.assertNotIn(key, self.host.engines)
        replay = (await self.rpc("turn/start", params))["result"]["turn"]
        self.assertEqual(replay["id"], first)
        await asyncio.sleep(0.15)
        self.assertEqual(runs, [True])
        self.assertEqual(len(self.host.store.turns(key)), 1)

    async def test_progress_refreshes_worker_silence_deadline(self):
        self.host.cfg.worker_silence = 0.15
        progress = []

        class ProgressBackend(Backend):
            async def run(self, prompt, emit, approve):
                for _ in range(6):
                    await asyncio.sleep(0.04)
                    progress.append(True)
                    await emit({"type": "progress", "text": "private-progress"})
                await emit({"type": "text", "delta": "ok"})

        self.host.factory = ProgressBackend
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        await self.rpc(
            "turn/start",
            {"threadId": key, "input": [{"type": "text", "text": "synthetic"}]},
        )
        await self.until(
            lambda: any(m.get("method") == "turn/completed" for m in self.conn.messages)
        )
        completed = next(
            m["params"]["turn"]
            for m in self.conn.messages
            if m.get("method") == "turn/completed"
        )
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(len(progress), 6)
        self.assertGreater(completed["durationMs"], 150)
        self.assertFalse(any(m.get("method") == "error" for m in self.conn.messages))

    async def test_approval_uses_its_own_timeout(self):
        self.host.cfg.worker_silence = 0.1
        self.host.cfg.approval = 0.6
        answers = []

        class ApprovalBackend(Backend):
            async def run(self, prompt, emit, approve):
                answers.append(await approve({"command": "synthetic command"}))
                await emit({"type": "text", "delta": "ok"})

        self.host.factory = ApprovalBackend
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        await self.rpc(
            "turn/start",
            {"threadId": key, "input": [{"type": "text", "text": "synthetic"}]},
        )
        await self.until(
            lambda: any(
                m.get("method") == "item/commandExecution/requestApproval"
                for m in self.conn.messages
            )
        )
        request = next(
            m
            for m in self.conn.messages
            if m.get("method") == "item/commandExecution/requestApproval"
        )
        await asyncio.sleep(0.2)
        self.assertIn(key, self.host.active)
        self.assertIn(request["id"], self.host.approvals)
        await self.host.handle(
            self.conn, {"id": request["id"], "result": {"decision": "decline"}}
        )
        await self.until(
            lambda: any(m.get("method") == "turn/completed" for m in self.conn.messages)
        )
        completed = next(
            m["params"]["turn"]
            for m in self.conn.messages
            if m.get("method") == "turn/completed"
        )
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(answers, [False])
        self.assertFalse(self.host.approvals)

    async def test_approval_decline_and_disconnect_resolve(self):
        for disconnect in (False, True):
            with self.subTest(disconnect=disconnect):
                answers = []

                class ApprovalBackend(Backend):
                    async def run(self, prompt, emit, approve):
                        answers.append(await approve({"command": "synthetic command"}))
                        await emit({"type": "text", "delta": "declined"})

                self.host.factory = ApprovalBackend
                conn = Connection()
                key = (await self.rpc("thread/start", conn=conn))["result"]["thread"][
                    "id"
                ]
                observer = Connection()
                await self.rpc("thread/resume", {"threadId": key}, observer)
                observer.messages.clear()
                conn.messages.clear()
                await self.rpc(
                    "turn/start",
                    {"threadId": key, "input": [{"type": "text", "text": "synthetic"}]},
                    conn,
                )
                await self.until(
                    lambda: any(
                        m.get("method") == "item/commandExecution/requestApproval"
                        for m in conn.messages
                    )
                )
                request = next(
                    m
                    for m in conn.messages
                    if m.get("method") == "item/commandExecution/requestApproval"
                )
                statuses = [
                    m["params"]["status"]
                    for m in conn.messages
                    if m.get("method") == "thread/status/changed"
                ]
                self.assertTrue(
                    any(
                        "waitingOnApproval" in s.get("activeFlags", [])
                        for s in statuses
                    )
                )
                if disconnect:
                    self.host.disconnect(conn)
                else:
                    await self.host.handle(
                        conn, {"id": request["id"], "result": {"decision": "decline"}}
                    )
                await self.until(lambda: key not in self.host.active)
                await self.until(lambda: not self.host.approvals)
                self.assertEqual(answers, [False])
                self.assertFalse(self.host.approvals)
                await self.until(
                    lambda: any(
                        m.get("method") == "turn/completed" for m in observer.messages
                    )
                )
                resolved = [
                    m
                    for m in observer.messages
                    if m.get("method") == "serverRequest/resolved"
                ]
                self.assertTrue(
                    any(m["params"]["requestId"] == request["id"] for m in resolved)
                )
                statuses = [
                    m["params"]["status"]
                    for m in observer.messages
                    if m.get("method") == "thread/status/changed"
                ]
                self.assertEqual(statuses[-1]["type"], "idle")

    async def test_blocked_and_dropped_response_retry_is_idempotent(self):
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        slow = Connection()
        slow.block_id = "slow"
        slow.drop = True
        params = {
            "threadId": key,
            "input": [{"type": "text", "text": "synthetic"}],
            "clientUserMessageId": "one",
        }
        task = asyncio.create_task(
            self.host.handle(
                slow, {"id": "slow", "method": "turn/start", "params": params}
            )
        )
        try:
            await asyncio.wait_for(slow.entered.wait(), 3)
            # A separate connection sees the committed admission even while
            # the transport reply is blocked.
            db_path = (
                self.root
                / "gateway"
                / "sessions"
                / "test"
                / "freehand"
                / "index.sqlite"
            )
            db = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
            try:
                rows = db.execute(
                    "SELECT body FROM turns WHERE thread=?", (key,)
                ).fetchall()
            finally:
                db.close()
            self.assertEqual(len(rows), 1)
            admitted = json.loads(rows[0][0])
            self.assertEqual(admitted["itemsView"], "full")
            self.assertEqual(admitted["items"][0]["type"], "userMessage")
            self.assertEqual(admitted["items"][0]["clientId"], "one")
            self.assertEqual(
                slow.blocked_message["result"]["turn"]["itemsView"], "notLoaded"
            )
            self.assertEqual(slow.blocked_message["result"]["turn"]["items"], [])
            self.assertFalse(
                any(
                    message.get("method") == "turn/started"
                    for message in self.conn.messages + slow.messages
                )
            )
            self.assertFalse(self.started.is_set())
            slow.release.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 3)
            replacement = Connection()
            retried = await self.rpc("turn/start", params, replacement)
            turn_id = retried["result"]["turn"]["id"]
            await self.idle()
            repeated = await self.rpc("turn/start", params, replacement)
            self.assertEqual(repeated["result"]["turn"]["id"], turn_id)
            resumed = await self.rpc("thread/resume", {"threadId": key}, replacement)
            restored = resumed["result"]["thread"]["turns"][0]
            self.assertEqual(restored["id"], turn_id)
            self.assertEqual(restored["itemsView"], "full")
            self.assertEqual(restored["items"][0]["clientId"], "one")
            completed = next(
                m["params"]["turn"]
                for m in replacement.messages
                if m.get("method") == "turn/completed"
            )
            self.assertEqual(completed["itemsView"], "full")
            self.assertEqual(completed["items"][0]["clientId"], "one")
            self.assertEqual(len(self.calls), 1)
        finally:
            slow.release.set()
            await asyncio.gather(task, return_exceptions=True)

    async def test_unknown_methods_and_invalid_params_do_not_leak(self):
        for method in ("unknown/method", "thread/xyz", "fs/writeFile"):
            reply = await self.rpc(
                method, {"path": "/synthetic/private", "body": "private"}
            )
            self.assertEqual(reply["error"]["code"], -32601)
            self.assertNotIn("private", json.dumps(reply))
        for params in ([], "private", 5):
            self.seq += 1
            ident = self.seq
            await self.host.handle(
                self.conn, {"id": ident, "method": "model/list", "params": params}
            )
            reply = self.conn.response(ident)
            self.assertEqual(reply["error"]["code"], -32602)
            self.assertNotIn("private", json.dumps(reply))
        self.assertFalse(self.calls)
        self.assertFalse((self.root / "private").exists())

    async def test_active_turn_settings(self):
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        turn = (
            await self.rpc(
                "turn/start",
                {"threadId": key, "input": [{"type": "text", "text": "synthetic"}]},
            )
        )["result"]["turn"]["id"]
        await asyncio.wait_for(self.started.wait(), 3)
        same = await self.rpc(
            "turn/settings/update",
            {"threadId": key, "turnId": turn, "effort": "medium"},
        )
        self.assertEqual(same["result"]["status"], "applied")
        missing = await self.rpc(
            "turn/settings/update", {"threadId": key, "turnId": "missing"}
        )
        self.assertEqual(missing["result"]["status"], "targetUnavailable")
        for change in ({"effort": "high"}, {"model": "other"}):
            reply = await self.rpc(
                "turn/settings/update", {"threadId": key, "turnId": turn, **change}
            )
            self.assertEqual(reply["error"]["code"], -32602)
        await self.idle()

    async def test_projectless_first_submission(self):
        await self.rpc(
            "config/batchWrite",
            {"edits": [{"keyPath": "model_reasoning_effort", "value": "high"}]},
        )
        folder = self.root / "Documents" / "Codex" / "2026-12-18" / "new-chat"
        for path in (folder.parent.parent, folder.parent, folder):
            reply = await self.rpc(
                "fs/createDirectory", {"path": str(path), "recursive": True}
            )
            self.assertIn("result", reply)
        self.assertTrue(folder.is_dir())
        key = (await self.rpc("thread/start", {"cwd": str(folder)}))["result"][
            "thread"
        ]["id"]
        params = {
            "threadId": key,
            "input": [{"type": "text", "text": "synthetic"}],
            "clientUserMessageId": "first",
        }
        first = (await self.rpc("turn/start", params))["result"]["turn"]["id"]
        await asyncio.wait_for(self.started.wait(), 3)
        duplicate = (await self.rpc("turn/start", params))["result"]["turn"]["id"]
        self.assertEqual(first, duplicate)
        bad = await self.rpc(
            "turn/start", {**params, "clientUserMessageId": "bad", "effort": "invalid"}
        )
        self.assertEqual(bad["error"]["code"], -32602)
        await self.idle()
        self.assertEqual(self.calls, [("openai/gpt-6-luna", "high")])
        resumed = (await self.rpc("thread/resume", {"threadId": key}))["result"]
        self.assertEqual(len(resumed["thread"]["turns"]), 1)
        self.assertEqual(resumed["reasoningEffort"], "high")

    def fake_service(self):
        self.enterContext(patch.object(service, "HOME", self.root / "gateway"))
        svc = service.Service(
            SimpleNamespace(profiles={self.profile.key: self.profile})
        )
        svc.hosts[self.profile.key] = self.host

        class Transport:
            def __init__(self):
                self.sent = []
                self.fail = False

            async def call(self, op, host, **kwargs):
                if self.fail:
                    raise OSError("synthetic transport failure")
                self.sent.append(json.loads(json.dumps(kwargs["message"])))

        svc.transport = Transport()
        return svc

    async def until(self, predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.005)

    async def test_picker_to_delivery_traces_survive_restart_and_interleaving(self):
        config.mkdir(self.root / "gateway")  # Service.serve normally secures HOME.
        svc = self.fake_service()
        self.host.on_timing = svc.timing
        self.host.on_turn_finished = svc.turn_finished
        client = service.Connection(svc.transport, self.host, "private-client", svc.log)

        async def send(method, **params):
            self.seq += 1
            await client.process({"id": self.seq, "method": method, "params": params})
            return next(x for x in svc.transport.sent if x.get("id") == self.seq)

        try:
            await send("initialize")
            await send("model/list")
            edits = [
                {"keyPath": "model", "value": "gpt-6-luna"},
                {"keyPath": "model_provider", "value": None},
                {"keyPath": "approval_policy", "value": "never"},
                {"keyPath": "sandbox_mode", "value": "danger-full-access"},
                {"keyPath": "model_reasoning_effort", "value": "medium"},
            ]
            denied = await send(
                "config/batchWrite",
                edits=[*edits, {"keyPath": "private-field", "value": "private-secret"}],
            )
            self.assertIn("error", denied)
            saved = await send("config/batchWrite", edits=edits)
            self.assertIn("result", saved)
            await send("config/read")
            keys = []
            for _ in range(2):
                key = (await send("thread/start"))["result"]["thread"]["id"]
                keys.append(key)
                await send(
                    "turn/start",
                    threadId=key,
                    input=[{"type": "text", "text": "private-input"}],
                )
            await self.until(lambda: len(self.calls) == 2)
            await svc.journal.sync()
            await self.idle()
            for _ in range(360):
                svc.log(self.profile.key, "thread/list")
            await svc.journal.sync()
            self.assertFalse(svc.journal.degraded)
            restored = service.Service(svc.cfg)
            rows = await restored.control({"op": "logs", "limit": 1000})
            failed, written = [r for r in rows if r["event"] == "config/batchWrite"]
            self.assertIn("other", failed["picker"])
            self.assertIn("providerReset", written["picker"])
            self.assertIn("policyIgnored", written["picker"])
            self.assertNotIn("danger-full-access", json.dumps(rows))
            self.assertEqual(written["delivery"], "sent")
            selected = await restored.control(
                {"op": "logs", "selectionRef": written["selectionRef"]}
            )
            self.assertIn("config/read", [r["event"] for r in selected])
            starts = [r for r in selected if r["event"] == "turn/start"]
            self.assertEqual(len(starts), 2)
            self.assertEqual(len({r["flow"] for r in starts}), 2)
            for start in starts:
                chain = await restored.control({"op": "logs", "trace": start["trace"]})
                self.assertEqual({r["flow"] for r in chain}, {start["flow"]})
                self.assertTrue(
                    {
                        "turn/admitted",
                        "worker/firstText",
                        "turn/saved",
                        "worker/completed",
                        "turn/completed",
                        "item/agentMessage/delta",
                    }
                    <= {r["event"] for r in chain}
                )
                self.assertEqual(len(chain), len({r["eventRef"] for r in chain}))
            for secret in [
                "private-",
                "synthetic reply",
                "gpt-6-luna",
                str(self.root),
                saved["result"]["version"],
                *keys,
            ]:
                self.assertNotIn(secret, json.dumps(rows))
        finally:
            client.disconnect()
            await asyncio.gather(client.task, return_exceptions=True)

    async def test_service_initialize_workspace_and_safe_diagnostics(self):
        svc = self.fake_service()
        pair = (self.profile.key, "synthetic-connection")
        event = {"host": pair[0], "connection": pair[1]}
        svc.event({**event, "op": "open"})
        client = svc.connections[pair]

        def send(message):
            svc.event({**event, "op": "message", "message": message})

        async def response(ident):
            await self.until(
                lambda: any(m.get("id") == ident for m in svc.transport.sent)
            )
            return next(m for m in svc.transport.sent if m.get("id") == ident)

        try:
            send({"id": 1, "method": "model/list"})
            self.assertEqual((await response(1))["error"]["code"], -32002)
            send({"id": 2, "method": "initialize", "params": []})
            self.assertEqual((await response(2))["error"]["code"], -32602)
            self.assertFalse(client.ready)
            send({"id": 3, "method": "initialize", "params": {}})
            self.assertIn("result", await response(3))
            await self.until(lambda: client.ready)
            folder = self.root / "Documents" / "Codex" / "synthetic"
            send(
                {
                    "id": 4,
                    "method": "fs/createDirectory",
                    "params": {"path": str(folder)},
                }
            )
            self.assertIn("result", await response(4))
            self.assertTrue(folder.is_dir())
            outside = self.root.parent / "synthetic-outside"
            send(
                {
                    "id": 5,
                    "method": "fs/createDirectory",
                    "params": {"path": str(outside)},
                }
            )
            self.assertEqual((await response(5))["error"]["code"], -32602)
            send(
                {
                    "id": 6,
                    "method": "fs/writeFile",
                    "params": {"path": str(folder / "file")},
                }
            )
            self.assertEqual((await response(6))["error"]["code"], -32601)
            send(
                {
                    "id": "private-id",
                    "method": "privateCustom/method",
                    "params": {"body": "private-body"},
                }
            )
            reply = await response("private-id")
            self.assertEqual(reply["error"]["code"], -32601)
            self.assertNotIn("private", reply["error"]["message"].lower())
            send({"id": 7, "method": {"private": "value"}, "params": "private-body"})
            self.assertEqual((await response(7))["error"]["code"], -32602)
            send("private-body")
            await self.until(
                lambda: any(r["event"] == "invalid message" for r in svc.proc_events)
            )
            await self.until(lambda: any("durationMs" in r for r in svc.proc_events))
            rows = list(svc.proc_events)
            for row in rows:
                self.assertLessEqual(
                    set(row),
                    {
                        "at",
                        "atMs",
                        "eventRef",
                        "trace",
                        "queueMs",
                        "workspace",
                        "protocol",
                        "directoryMode",
                        "replyMs",
                        "delivery",
                        "agent",
                        "event",
                        "code",
                        "outcome",
                        "durationMs",
                        "reason",
                    },
                )
                self.assertIsInstance(row["atMs"], int)
                if "durationMs" in row:
                    self.assertIsInstance(row["durationMs"], int)
            self.assertTrue(any(r.get("protocol", {}).get("failure") for r in rows))
            serialized = json.dumps(rows)
            for private in (
                "privateCustom",
                "private-id",
                "private-body",
                str(self.root),
                pair[1],
            ):
                self.assertNotIn(private, serialized)
            self.assertTrue(
                any(
                    r.get("code") == -32602 and r.get("outcome") == "error"
                    for r in rows
                )
            )
            self.assertTrue(
                any(r.get("code") == 0 and r.get("outcome") == "ok" for r in rows)
            )
            error_reasons = {r["reason"] for r in rows if r.get("outcome") == "error"}
            self.assertIn("Initialize first", error_reasons)
            self.assertIn("Invalid or out-of-scope request", error_reasons)
            self.assertIn("Method not supported by this host", error_reasons)
            self.assertLessEqual(
                error_reasons,
                {
                    "Initialize first",
                    "Invalid or out-of-scope request",
                    "Method not supported by this host",
                    "Path outside the authorized workspace",
                },
            )
            self.assertFalse((folder / "file").exists())
        finally:
            svc.event({**event, "op": "close"})
            await asyncio.gather(client.task, return_exceptions=True)

    async def test_service_reconnect_and_failed_send(self):
        svc = self.fake_service()
        pair = (self.profile.key, "synthetic-connection")
        event = {"host": pair[0], "connection": pair[1]}
        svc.event({**event, "op": "open"})
        old = svc.connections[pair]
        svc.event({**event, "op": "open"})
        current = svc.connections[pair]
        await asyncio.gather(old.task, return_exceptions=True)
        self.assertIs(svc.connections[pair], current)
        svc.event(
            {**event, "op": "message", "message": {"id": 1, "method": "initialize"}}
        )
        await self.until(lambda: current.ready)
        svc.transport.fail = True
        svc.event(
            {**event, "op": "message", "message": {"id": 2, "method": "model/list"}}
        )
        await asyncio.wait_for(asyncio.gather(current.task, return_exceptions=True), 3)
        await self.until(lambda: pair not in svc.connections)
        self.assertTrue(current.closed)
        self.assertTrue(
            any(r.get("outcome") == "disconnected" for r in svc.proc_events)
        )
        self.assertNotIn(pair[1], json.dumps(list(svc.proc_events)))

    async def test_final_save_failure_releases_slot_and_preserves_dedup(self):
        key = (await self.rpc("thread/start"))["result"]["thread"]["id"]
        params = {
            "threadId": key,
            "input": [{"type": "text", "text": "synthetic"}],
            "clientUserMessageId": "first",
        }
        save = self.host.store.save_turn
        saved_statuses = []

        def fail_completed(turn):
            saved_statuses.append(turn["status"])
            if turn["status"] == "completed":
                raise sqlite3.OperationalError("private-sqlite-test-detail")
            save(turn)

        with patch.object(self.host.store, "save_turn", side_effect=fail_completed):
            first = (await self.rpc("turn/start", params))["result"]["turn"]["id"]
            await asyncio.wait_for(self.started.wait(), 3)
            await self.idle()
        self.assertIn("inProgress", saved_statuses)
        self.assertIn("completed", saved_statuses)
        self.assertNotIn(key, self.host.active)
        completed = [
            m for m in self.conn.messages if m.get("method") == "turn/completed"
        ]
        self.assertTrue(completed)
        self.assertIn(
            completed[-1]["params"]["turn"]["status"], {"failed", "interrupted"}
        )
        self.assertNotIn("private-sqlite-test-detail", json.dumps(self.conn.messages))
        stored = self.host.store.turns(key)[0]
        self.assertIn(stored["status"], {"failed", "interrupted"})
        retry = (await self.rpc("turn/start", params))["result"]["turn"]["id"]
        self.assertEqual(first, retry)
        self.assertEqual(len(self.calls), 1)
        next_turn = await self.rpc(
            "turn/start", {**params, "clientUserMessageId": "second"}
        )
        self.assertIn("result", next_turn)
        await self.idle()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.host.store.turns(key)[-1]["status"], "completed")

    async def test_service_distinguishes_rpc_acceptance_from_turn_failure(self):
        svc = self.fake_service()
        callback = self.enterContext(
            patch.object(svc, "turn_finished", wraps=svc.turn_finished)
        )
        self.host.on_turn_finished = callback
        pair = (self.profile.key, "synthetic-connection")
        event = {"host": pair[0], "connection": pair[1]}
        svc.event({**event, "op": "open"})
        client = svc.connections[pair]

        def send(message):
            svc.event({**event, "op": "message", "message": message})

        async def response(ident):
            await self.until(
                lambda: any(m.get("id") == ident for m in svc.transport.sent)
            )
            return next(m for m in svc.transport.sent if m.get("id") == ident)

        try:
            send({"id": 1, "method": "initialize"})
            await response(1)
            send({"id": 2, "method": "thread/start"})
            key = (await response(2))["result"]["thread"]["id"]
            save = self.host.store.save_turn

            def fail_completed(turn):
                if turn["status"] == "completed":
                    raise sqlite3.OperationalError("private-sqlite-test-detail")
                save(turn)

            with patch.object(self.host.store, "save_turn", side_effect=fail_completed):
                send(
                    {
                        "id": 3,
                        "method": "turn/start",
                        "params": {
                            "threadId": key,
                            "input": [{"type": "text", "text": "synthetic"}],
                            "clientUserMessageId": "first",
                        },
                    }
                )
                self.assertIn("result", await response(3))
                await asyncio.wait_for(self.started.wait(), 3)
                self.finish.set()
                await self.until(lambda: callback.call_count > 0)
            agent, status, duration = callback.call_args.args
            self.assertEqual(agent, self.profile.key)
            self.assertIn(status, {"failed", "interrupted"})
            self.assertIsInstance(duration, int)
            rows = list(svc.proc_events)
            self.assertTrue(
                any(r["event"] == "turn/start" and r.get("code") == 0 for r in rows)
            )
            self.assertTrue(
                any(
                    r["event"] == "worker/completed" and r.get("outcome") == status
                    for r in rows
                )
            )
            self.assertTrue(
                any(
                    r["event"] == "turn/completed" and r.get("outcome") == "sent"
                    for r in rows
                )
            )
            self.assertNotIn(
                "private-sqlite-test-detail", json.dumps(rows + svc.transport.sent)
            )
        finally:
            svc.event({**event, "op": "close"})
            await asyncio.gather(client.task, return_exceptions=True)
