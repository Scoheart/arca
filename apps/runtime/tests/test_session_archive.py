import asyncio
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
import uuid

from agw.catalog import ADAPTERS
from agw.session_archive import SessionArchive, project, MAX_ROW_BYTES, sensitive_text

ACCOUNT = "a" * 20
START = 1800000000000


def ident(n):
    return str(uuid.UUID(int=n, version=4))


def sample():
    return dict(
        id=ident(2),
        status="completed",
        error=None,
        items=[
            dict(
                type="userMessage",
                id=ident(3),
                text="你好，第一轮",
                content=["private"],
            ),
            dict(
                type="commandExecution",
                id=ident(4),
                command="echo ok",
                aggregatedOutput="tail",
                status="completed",
                exitCode=0,
                durationMs=10,
            ),
            dict(type="agentMessage", id=ident(5), text="回复"),
            dict(type="reasoning", id=ident(6), text="hidden"),
        ],
    )


def meta():
    return dict(
        id=ident(1),
        name="会话",
        model="model",
        modelProvider="provider",
        _effort="high",
        cwd="/project",
        queued=["private"],
        native="private",
    )


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.base = self.home / "sessions" / ACCOUNT
        self.base.mkdir(parents=True, mode=0o700)
        self.archive = SessionArchive(self.home, ACCOUNT)
        self.profile = SimpleNamespace(key="freehand", kind="freehand")

    def row(self, **kw):
        return project(sample(), meta(), self.profile, ACCOUNT, START, START + 25, **kw)

    def test_default_generation_and_scope(self):
        self.assertIsNone(self.archive.generation())
        self.assertFalse((self.base / ".archive").exists())
        generation = self.archive.enable()
        self.assertRegex(generation, r"^[0-9a-f]{32}$")
        self.assertEqual(SessionArchive(self.home, ACCOUNT).generation(), generation)
        self.archive.disable()
        next_generation = self.archive.enable()
        self.assertNotEqual(generation, next_generation)
        self.assertFalse(self.archive.record(generation, self.row()))
        self.assertTrue(self.archive.record(next_generation, self.row()))
        self.assertFalse(self.archive.record(next_generation, self.row()))
        self.archive.disable()
        self.assertFalse(self.archive.record(next_generation, self.row()))
        self.assertEqual(self.archive.status()["events"], 1)
        db = self.base / ".archive" / "events.sqlite"
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)
        with sqlite3.connect(db) as conn:
            digest, stamp, data = conn.execute("SELECT * FROM events").fetchone()
        self.assertEqual(digest, hashlib.sha256(data.encode()).hexdigest())
        self.assertEqual(stamp, START + 25)
        self.assertIn("你好", data)

    def test_all_registered_backends_and_projection(self):
        for key in ADAPTERS:
            with self.subTest(agent=key):
                self.profile = SimpleNamespace(key=key, kind=key)
                row = self.row(outputs={ident(4): "长" * 70000})
                self.assertEqual((row["agent"], row["backend"]), (key, key))
                self.assertEqual(row["schema"], "agw.session.v1")
                self.assertEqual(
                    row["scope"],
                    hashlib.sha256(("agw.session.v1:" + ACCOUNT).encode()).hexdigest(),
                )
                self.assertEqual(len(row["items"]), 3)
                self.assertEqual(row["items"][1]["output"], "长" * 70000)
                self.assertEqual(set(row["items"][0]), {"type", "id", "text"})
                self.assertNotIn("queued", row)
                self.assertNotIn("hidden", json.dumps(row))

    def test_sensitive_fields_and_failures(self):
        turn = sample()
        turn.update(status="interrupted", error={"message": "Bearer sk-abcdefghijk"})
        turn["items"][0]["text"] = "api_key=secret-value"
        row = project(turn, meta(), self.profile, ACCOUNT, START, START + 1)
        self.assertIsNone(row["error"])
        self.assertIsNone(row["items"][0]["text"])
        self.assertEqual(row["omitted"], 2)
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(row["items"][2]["text"], "回复")

    def test_unsafe_paths_and_oversize(self):
        self.archive.enable()
        generation = self.archive.generation()
        row = self.row(outputs={ident(4): "x" * MAX_ROW_BYTES})
        self.assertFalse(self.archive.record(generation, row))
        self.assertGreater(self.archive.status()["dropped"], 0)
        enabled = self.base / ".archive" / "enabled"
        enabled.unlink()
        target = self.home / "other"
        target.write_text("a" * 32)
        target.chmod(0o600)
        enabled.symlink_to(target)
        with self.assertRaises((ValueError, OSError)):
            self.archive.generation()
        enabled.unlink()
        os.link(target, enabled)
        with self.assertRaises((ValueError, OSError)):
            self.archive.generation()

    def test_precise_credentials_and_immutable_turn(self):
        for text in (
            "讨论 token 用量和成本",
            "token cost is low",
            "https://example.test/?q=test",
        ):
            self.assertFalse(sensitive_text(text))
        for text in (
            "Authorization: Bearer abcdefghijkl",
            "api_key=abcdef123456",
            "op://vault/item/field",
            "https://example.test/?access_token=abc",
            "sk-abcdefghijklmno",
            "pairing_code=abcd",
            '{"password":"synthetic-value"}',
            '{"api_key":"fixture-123"}',
            "OPENAI_API_KEY=fixture-value",
            "AWS_SECRET_ACCESS_KEY=fixture-value",
            "AccessKeyId=abc",
            "private_key=x",
            "TOKEN=x",
            "Basic abcdefgh",
            "pairing_codes=abcd",
            "https://example.test/?client_secret=x",
        ):
            self.assertTrue(sensitive_text(text))
        generation = self.archive.enable()
        first = self.row()
        self.assertTrue(self.archive.record(generation, first))
        self.assertFalse(self.archive.record(generation, {**first, "title": "changed"}))
        self.assertEqual(self.archive.status()["events"], 1)
        self.assertEqual(
            self.archive.status()["bytes"],
            len(
                json.dumps(
                    first, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode()
            ),
        )

    def test_account_rejects_traversal(self):
        with self.assertRaises(ValueError):
            SessionArchive(self.home, "../other")


class TurnArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_overflow_is_bounded_and_counted(self):
        from unittest.mock import patch
        from agw import session_archive

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "sessions" / ACCOUNT).mkdir(parents=True)
            archive = SessionArchive(home, ACCOUNT)
            generation = archive.enable()
            previous_jobs = list(session_archive._jobs)
            previous_drops = dict(session_archive._drops)
            previous_writer = session_archive._writer
            self.assertFalse(previous_jobs)
            self.assertFalse(previous_drops)
            self.assertIsNone(previous_writer)
            try:
                session_archive._writer = object()
                args = (
                    sample(),
                    meta(),
                    SimpleNamespace(key="freehand", kind="freehand"),
                    ACCOUNT,
                    START,
                    START + 25,
                )
                with patch.object(session_archive, "QUEUE_LIMIT", 1):
                    session_archive.submit(archive, generation, args, {})
                    session_archive.submit(archive, generation, args, {})
                    self.assertEqual(len(session_archive._jobs), 1)
                    self.assertEqual(sum(value[1] for value in session_archive._drops.values()), 1)
                session_archive._writer = asyncio.create_task(session_archive._drain())
                self.assertTrue(await session_archive.drain())
                self.assertEqual(archive.status()["events"], 1)
                self.assertEqual(archive.status()["dropped"], 1)
            finally:
                if session_archive._writer is not None:
                    session_archive._writer.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await session_archive._writer
                session_archive._jobs.clear()
                session_archive._jobs.extend(previous_jobs)
                session_archive._drops.clear()
                session_archive._drops.update(previous_drops)
                session_archive._writer = previous_writer

    async def test_published_turn_and_untruncated_tool_output(self):
        import asyncio
        from unittest.mock import patch
        from agw.turn import Turn
        from agw.protocol import user_item
        from agw import session_archive

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            from agw import config

            self.enterContext(patch.object(config, "HOME", home))
            (home / "sessions" / ACCOUNT).mkdir(parents=True)
            archive = SessionArchive(home, ACCOUNT)
            archive.enable()

            class Host:
                account = ACCOUNT
                profile = SimpleNamespace(key="freehand", kind="freehand")
                cfg = SimpleNamespace(worker_silence=600)
                active = {}
                engines = {}
                failed = set()
                touched = {}
                on_turn_finished = None
                on_timing = None
                store = SimpleNamespace(save_turn=lambda turn: None)

                async def notify(self, *args, **kw):
                    pass

                async def release(self, *args):
                    pass

            host = Host()
            m = meta()
            work = Turn(host, m, None, None, "第一问", "private-client-id")
            host.active[work.key] = work
            await work.emit({"type": "text", "delta": "公开回答"})
            await work.emit(
                {
                    "type": "tool_start",
                    "id": "private-native-id",
                    "name": "bash",
                    "command": "echo hi",
                }
            )
            await work.emit(
                {"type": "tool_delta", "id": "private-native-id", "delta": "甲" * 70000}
            )
            self.assertEqual(
                len(work.tools["private-native-id"].item["aggregatedOutput"]), 65536
            )
            await work.emit({"type": "tool_end", "id": "private-native-id", "ok": True})
            await work.begin(user_item("第二问", "private-steered-id"))
            await work.emit(
                {
                    "type": "tool_start",
                    "id": "second",
                    "name": "bash",
                    "command": "echo done",
                }
            )
            await work.emit({"type": "tool_delta", "id": "second", "delta": "discard"})
            await work.emit(
                {"type": "tool_end", "id": "second", "ok": True, "output": "覆盖结果"}
            )
            await work.finish("completed")
            async with asyncio.timeout(5):
                while archive.status()["events"] < 1:
                    await asyncio.sleep(0.01)
            with sqlite3.connect(archive.base / "events.sqlite") as db:
                row = json.loads(db.execute("SELECT data FROM events").fetchone()[0])
            self.assertEqual(
                [i["text"] for i in row["items"] if i["type"] == "userMessage"],
                ["第一问", "第二问"],
            )
            outputs = [
                i["output"] for i in row["items"] if i["type"] == "commandExecution"
            ]
            self.assertEqual(outputs, ["甲" * 70000, "覆盖结果"])
            self.assertNotIn("private-client-id", json.dumps(row))
            self.assertNotIn("private-native-id", json.dumps(row))
            self.assertNotIn("private-steered-id", json.dumps(row))
            # An archive failure cannot strand an active turn or suppress completion.
            second = Turn(host, m, None, None, "失败测试")
            host.active[second.key] = second
            with patch.object(
                session_archive, "submit", side_effect=RuntimeError("synthetic")
            ):
                await second.finish("interrupted")
            self.assertNotIn(second.key, host.active)
            self.assertEqual(second.turn["status"], "interrupted")

    async def test_registered_turns_and_background_failure(self):
        from unittest.mock import patch
        from agw import config, session_archive
        from agw.turn import Turn

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self.enterContext(patch.object(config, "HOME", home))
            (home / "sessions" / ACCOUNT).mkdir(parents=True)
            archive = SessionArchive(home, ACCOUNT)
            archive.enable()

            class Host:
                account = ACCOUNT
                cfg = SimpleNamespace(worker_silence=600)
                on_timing = on_turn_finished = None

                def __init__(self, key):
                    self.profile = SimpleNamespace(key=key, kind=key)
                    self.active, self.engines, self.touched = {}, {}, {}
                    self.failed = set()
                    self.store = SimpleNamespace(save_turn=lambda turn: None)

                async def notify(self, *args, **kw):
                    pass

                async def release(self, *args):
                    pass

            for key in ADAPTERS:
                host = Host(key)
                work = Turn(host, meta(), None, None, "多轮问题", "private-client")
                host.active[work.key] = work
                await work.emit({"type": "text", "delta": "公开回答"})
                await work.finish("interrupted" if key == "pi" else "completed")
                self.assertNotIn(work.key, host.active)
            self.assertTrue(await session_archive.drain())
            self.assertEqual(archive.status()["events"], len(ADAPTERS))
            host = Host("freehand")
            work = Turn(host, meta(), None, None, "失败")
            host.active[work.key] = work
            with patch.object(
                session_archive, "project", side_effect=RuntimeError("synthetic")
            ):
                await work.finish("failed")
                self.assertTrue(await session_archive.drain())
            self.assertEqual(work.turn["status"], "failed")
            self.assertNotIn(work.key, host.active)
            self.assertGreater(archive.status()["dropped"], 0)

    async def test_publish_precedes_archive_even_when_delivery_fails(self):
        from unittest.mock import patch
        from agw import config, session_archive
        from agw.turn import Turn

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self.enterContext(patch.object(config, "HOME", home))
            (home / "sessions" / ACCOUNT).mkdir(parents=True)
            archive = SessionArchive(home, ACCOUNT)
            archive.enable()

            class Host:
                account = ACCOUNT
                profile = SimpleNamespace(key="freehand", kind="freehand")
                cfg = SimpleNamespace(worker_silence=600)
                on_timing = on_turn_finished = None

                def __init__(self):
                    self.active, self.engines, self.touched = {}, {}, {}
                    self.failed = set()
                    self.store = SimpleNamespace(save_turn=lambda turn: None)

                async def notify(self, key, method, **kw):
                    if method == "turn/completed":
                        self_test.assertFalse(submit.called)
                        raise RuntimeError("synthetic disconnect")

                async def release(self, *args):
                    pass

            self_test = self
            host = Host()
            work = Turn(host, meta(), None, None, "问题")
            host.active[work.key] = work
            with patch.object(
                session_archive, "submit", wraps=session_archive.submit
            ) as submit:
                with self.assertRaises(RuntimeError):
                    await work.finish("completed")
                self.assertTrue(submit.called)
            self.assertNotIn(work.key, host.active)
            self.assertTrue(await session_archive.drain())
            self.assertEqual(archive.status()["events"], 1)


if __name__ == "__main__":
    unittest.main()
