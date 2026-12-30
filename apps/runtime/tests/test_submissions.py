import asyncio
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend


class Client:
    def __init__(self):
        self.events = []

    async def __call__(self, event):
        self.events.append(event)


class SyntheticBackend(Backend):
    async def run(self, prompt, emit, approve):
        await emit({"type": "text", "delta": "ok"})


class SubmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "project"
        self.home = self.base / "home"
        self.state = self.base / "state"
        for path in (self.root, self.home, self.state):
            path.mkdir()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), AGW_HOME=str(self.state))
        )
        self.enterContext(patch.object(config, "HOME", self.state))
        self.enterContext(patch.object(engine, "HOME", self.state))
        self.enterContext(patch.object(config, "sandbox", return_value=()))
        self.profile = config.Profile(
            "freehand",
            "freehand",
            "Synthetic",
            "/unused",
            self.root,
            (config.LUNA_ROUTE,),
            {
                "provider": "openai-responses",
                "api_base": "https://ai-gateway.scoheart.com/api/model/v1",
            },
        )
        cfg = SimpleNamespace(limit=4, approval=1, idle=60)
        self.host = engine.Host(cfg, self.profile, "test", {}, SyntheticBackend)
        self.addAsyncCleanup(self.host.close)
        self.client = Client()
        self.key = (await self.ask("thread/start"))["thread"]["id"]

    async def ask(self, method, **params):
        return await self.host.request(self.client, method, params)

    async def add(self, client, text="synthetic"):
        return await self.ask(
            "thread/queue/add",
            threadId=self.key,
            clientUserMessageId=client,
            input=[{"type": "text", "text": text}],
        )

    async def queue(self):
        return (await self.ask("thread/queue/list", threadId=self.key))["data"]

    async def complete(self):
        async with asyncio.timeout(3):
            while self.key in self.host.active:
                await asyncio.sleep(0.01)

    async def test_start_removes_queue_and_inserts_turn_atomically(self):
        queued = (await self.add("first"))["queuedSubmission"]
        # A turn and the queue entry for the same client must never coexist
        # in a committed thread update.
        self.host.store.db.executescript("""
            CREATE TRIGGER reject_stale_queue BEFORE UPDATE OF meta ON threads
            WHEN EXISTS (
                SELECT 1 FROM turns t, json_each(json_extract(NEW.meta, '$.queued')) q
                WHERE t.thread = NEW.id
                  AND t.client = json_extract(q.value, '$.clientUserMessageId')
            )
            BEGIN SELECT RAISE(ABORT, 'synthetic stale queue'); END;
        """)
        result = await self.ask(
            "thread/queue/start", threadId=self.key, queuedSubmissionId=queued["id"]
        )
        self.assertIn("turn", result)
        self.assertEqual(await self.queue(), [])
        await self.complete()
        self.assertEqual(len(self.host.store.turns(self.key)), 1)

    async def test_failed_start_preserves_queue_and_no_turn(self):
        queued = (await self.add("first"))["queuedSubmission"]
        self.host.store.db.executescript("""
            CREATE TRIGGER fail_meta_after_insert BEFORE UPDATE OF meta ON threads
            WHEN EXISTS (SELECT 1 FROM turns WHERE thread = NEW.id)
            BEGIN SELECT RAISE(ABORT, 'synthetic storage failure'); END;
        """)
        with self.assertRaises((sqlite3.Error, ValueError, RuntimeError)):
            await self.ask(
                "thread/queue/start", threadId=self.key, queuedSubmissionId=queued["id"]
            )
        self.assertEqual([x["id"] for x in await self.queue()], [queued["id"]])
        self.assertEqual(self.host.store.turns(self.key), [])
        self.assertNotIn(self.key, self.host.active)

    async def test_executed_client_cannot_be_queued_again(self):
        await self.add("once")
        await self.ask("thread/queue/start", threadId=self.key)
        await self.complete()
        self.assertEqual(len(self.host.store.turns(self.key)), 1)
        try:
            await self.add("once")
        except ValueError:
            pass
        self.assertEqual(await self.queue(), [])
        self.assertEqual(len(self.host.store.turns(self.key)), 1)

    async def test_update_cannot_exceed_total_queue_limit(self):
        first = (await self.add("one", "a" * 128000))["queuedSubmission"]
        await self.add("two", "b" * 128000)
        with self.assertRaises(ValueError):
            await self.ask(
                "thread/queue/update",
                threadId=self.key,
                queuedSubmissionId=first["id"],
                input=[{"type": "text", "text": "a" * 128001}],
            )
        self.assertEqual(
            sum(len(x["input"][0]["text"]) for x in await self.queue()), 256000
        )

    async def test_blank_client_ids_rejected(self):
        for client in ("", "   ", "\t\n", 42):
            with self.subTest(client=client):
                with self.assertRaises(ValueError):
                    await self.add(client)
                with self.assertRaises(ValueError):
                    await self.ask(
                        "turn/start",
                        threadId=self.key,
                        clientUserMessageId=client,
                        input=[{"type": "text", "text": "synthetic"}],
                    )
        self.assertEqual(await self.queue(), [])
        self.assertFalse(self.host.active)

    async def test_thread_list_maps_projectless_alias(self):
        alias = self.home / "Documents" / "Codex"
        await self.ask("fs/createDirectory", path=str(alias))
        mapped = self.root / "Documents" / "Codex"
        thread = (await self.ask("thread/start", cwd=str(alias)))["thread"]
        self.assertEqual(thread["cwd"], str(mapped))
        for cwd in (str(alias), [str(alias)], str(mapped)):
            with self.subTest(cwd=cwd):
                rows = (await self.ask("thread/list", cwd=cwd))["data"]
                self.assertEqual([r["id"] for r in rows], [thread["id"]])
        self.assertFalse(alias.exists())

    async def test_batch_write_accepts_only_null_service_tier_clear(self):
        result = await self.ask(
            "config/batchWrite",
            edits=[
                {"keyPath": "model_reasoning_effort", "value": "high"},
                {"keyPath": "service_tier", "value": None},
            ],
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.host.default_effort, "high")
        version = self.host.preference_version
        with self.assertRaises(ValueError):
            await self.ask(
                "config/batchWrite",
                edits=[{"keyPath": "service_tier", "value": "fast"}],
            )
        self.assertEqual(self.host.preference_version, version)
