"""Slow mobile links must not impose one round trip per token."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock

from agw.journal import Journal, safe_timings
from agw.turn import TextDelivery, Turn


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_id_callback_uses_exact_turn_id(self):
        callback = Mock()

        async def notify(_key, _method, **_params):
            return None

        host = SimpleNamespace(
            profile=SimpleNamespace(key="freehand"),
            cfg=SimpleNamespace(),
            notify=notify,
            on_timing=None,
            on_request_id=callback,
            store=Mock(),
        )
        turn = Turn(host, {"id": "thread-target", "cwd": "/tmp"}, None, None, "synthetic")
        request_id = "00000000-0000-4000-8000-000000000001"

        await turn.emit({"type": "request_id", "requestId": request_id})

        callback.assert_called_once_with(
            "freehand", "thread-target", turn.turn["id"], request_id
        )

    async def test_first_chunk_immediate_tail_ordered_and_bounded(self):
        gate = asyncio.Event()
        chunks = []

        async def slow(method, **params):
            self.assertEqual(method, "item/agentMessage/delta")
            self.assertEqual(params["itemId"], "first")
            chunks.append(params["delta"])
            await gate.wait()

        stream = TextDelivery(slow)
        self.addAsyncCleanup(stream.cancel)
        await stream.push("first", "你")
        self.assertEqual(chunks, ["你"])
        for _ in range(128):
            await stream.push("first", "好" * 128)
        self.assertEqual(stream.size, stream.LIMIT)
        blocked = asyncio.create_task(stream.push("first", "end"))
        await asyncio.sleep(0)
        self.assertFalse(blocked.done())
        gate.set()
        await asyncio.wait_for(blocked, 1)
        await asyncio.wait_for(stream.flush(), 1)
        self.assertEqual(chunks, ["你", "好" * stream.LIMIT, "end"])
        self.assertIsNone(stream.writer)
        self.assertEqual(stream.size, 0)

    async def test_flush_cancel_and_no_orphan_or_duplicate(self):
        entered = asyncio.Event()
        stopped = asyncio.Event()

        async def never(method, **params):
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                stopped.set()

        stream = TextDelivery(never)
        await stream.push("a", "first")
        await entered.wait()
        await stream.push("a", "next")
        drain = asyncio.create_task(stream.flush())
        await asyncio.sleep(0)
        drain.cancel()
        await asyncio.gather(drain, return_exceptions=True)
        await asyncio.wait_for(stream.cancel(), 1)
        self.assertTrue(stopped.is_set())
        self.assertEqual(stream.pending, [])
        self.assertIsNone(stream.writer)

    async def test_tool_boundary_never_splices_distinct_answers(self):
        events = []

        async def notify(key, method, **params):
            await asyncio.sleep(0.001)
            events.append((method, params.get("itemId"), params.get("delta")))

        host = SimpleNamespace(
            profile=SimpleNamespace(key="alpha"),
            cfg=SimpleNamespace(),
            notify=notify,
            on_timing=None,
            store=Mock(),
        )
        turn = Turn(host, {"id": "thread", "cwd": "/tmp"}, None, None, "synthetic")
        for text in ("a", "b", "c"):
            await turn.emit({"type": "text", "delta": text})
        await turn.emit({"type": "tool_start", "id": "t", "command": "test"})
        await turn.emit({"type": "tool_end", "id": "t", "ok": True})
        for text in ("d", "e"):
            await turn.emit({"type": "text", "delta": text})
        await turn.end_answer()
        items = [i for i in turn.turn["items"] if i["type"] == "agentMessage"]
        self.assertEqual([item["text"] for item in items], ["abc", "de"])
        for item in items:
            self.assertEqual(
                "".join(text for _, ident, text in events if ident == item["id"]),
                item["text"],
            )
        self.assertEqual(
            [name for name, _, _ in events],
            [
                "item/started",
                "item/agentMessage/delta",
                "item/agentMessage/delta",
                "item/completed",
                "item/started",
                "item/completed",
                "item/started",
                "item/agentMessage/delta",
                "item/agentMessage/delta",
                "item/completed",
            ],
        )

    async def test_concurrent_summary_only_contains_valid_timing_fields(self):
        timings = {
            "model/request": 17,
            "context/ready": 11,
            "private": 1,
            "worker/starting": False,
            "worker/spawned": -1,
            "worker/firstText": "private",
        }
        expected = {"model/request": 17, "context/ready": 11}
        self.assertEqual(safe_timings(timings), expected)
        with tempfile.TemporaryDirectory() as d:
            journal = Journal(Path(d), {"alpha"})
            journal.log("alpha", "worker/completed")["timingsMs"] = timings
            journal.log("alpha", "worker/completed")["timingsMs"] = {"worker/ready": 7}
            journal.flush()
            self.assertNotIn("private", journal.path.read_text())
            restored = Journal(Path(d), {"alpha"})
            self.assertEqual(
                [row["timingsMs"] for row in restored.rows],
                [expected, {"worker/ready": 7}],
            )
            self.assertNotIn("private", json.dumps(list(restored.rows)))
