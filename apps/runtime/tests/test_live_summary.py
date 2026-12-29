"""Live summary delivery and opt-in Pi history."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
import unittest

from agw.turn import Turn


class LiveSummaryTests(unittest.IsolatedAsyncioTestCase):
    def make_turn(self, enabled):
        events = []

        async def notify(key, method, **data):
            await asyncio.sleep(0)
            events.append((method, deepcopy(data)))

        host = SimpleNamespace(
            profile=SimpleNamespace(options=dict(live_reasoning=enabled)),
            store=SimpleNamespace(save_turn=lambda _: None),
            cfg=SimpleNamespace(), notify=notify, on_timing=None,
        )
        turn = Turn(host, dict(id="live", cwd="/tmp"), None, None, "probe")
        return turn, events

    async def test_retention_boundaries(self):
        for kind, ephemeral, redacted in (("pi", True, False), ("pi", False, True), ("other", False, False)):
            turn, events = self.make_turn(True)
            turn.profile.kind = kind
            turn.profile.options["persist_visible_summaries"] = True
            turn.meta["ephemeral"] = ephemeral
            await turn.emit(dict(type="summary_delta", delta="sample"))
            await turn.emit(dict(type="summary_end", redacted=redacted))
            self.assertNotIn("sample", repr(turn.turn))
            if redacted:
                self.assertEqual(events[-1][1]["item"]["summary"], [])

    async def test_ordered_transient_summary(self):
        turn, events = self.make_turn(True)
        for chunk in ("first", " second", " 第三"):
            await turn.emit(dict(type="summary_delta", delta=chunk))
        await turn.emit(dict(type="text", delta="ok"))
        await turn.end_answer()
        self.assertEqual(events[0][1]["item"]["type"], "reasoning")
        self.assertEqual(events[1][0], "item/reasoning/summaryPartAdded")
        ident = events[0][1]["item"]["id"]
        parts = [p for m, p in events if m == "item/reasoning/summaryTextDelta"]
        self.assertTrue(all(p["itemId"] == ident and p["summaryIndex"] == 0 for p in parts))
        text = "".join(p["delta"] for p in parts)
        self.assertEqual(text, "first second 第三")
        self.assertEqual(events[-4][1]["item"]["summary"], [text])
        self.assertEqual(events[-3][1]["item"]["type"], "agentMessage")
        self.assertEqual(events[-1][1]["item"]["text"], "ok")
        self.assertNotIn("first", repr(turn.turn))

    async def test_opt_in_and_no_arbitrary_progress(self):
        for enabled in (False, None, "true"):
            turn, events = self.make_turn(enabled)
            await turn.emit(dict(type="summary_delta", delta="not allowed"))
            await turn.emit(dict(type="summary_end"))
            self.assertFalse(events)
        turn, events = self.make_turn(True)
        await turn.emit(dict(type="progress", text="private"))
        await turn.emit(dict(type="summary_delta", delta={"signature": "opaque"}))
        self.assertFalse(events)

    async def test_bounded_across_blocks_and_tool_boundary(self):
        turn, events = self.make_turn(True)
        turn.live_summary_left = 6
        await turn.emit(dict(type="summary_delta", delta="123"))
        await turn.emit(dict(type="tool_start", id="t", name="read", command="pwd"))
        await turn.emit(dict(type="tool_end", id="t", ok=True, output="test"))
        await turn.emit(dict(type="summary_delta", delta="456789"))
        await turn.emit(dict(type="summary_end"))
        await turn.emit(dict(type="summary_delta", delta="skip"))
        await turn.end_summary()
        items = [p["item"] for m,p in events if m == "item/completed"]
        self.assertEqual(items[0]["summary"], ["123"])
        self.assertNotEqual(items[0]["id"], items[-1]["id"])
        self.assertEqual(items[-1]["summary"], ["456\n…"])
        self.assertNotIn("789", repr(events))
        self.assertIsNone(turn.live_summary)

    async def test_tool_preambles_are_not_final_answers(self):
        turn, events = self.make_turn(True)
        for n in range(3):
            await turn.emit(dict(type="text", delta="progress"))
            await turn.emit(dict(type="tool_start", id=str(n), name="bash", command="pwd"))
            await turn.emit(dict(type="tool_end", id=str(n), ok=True))
        await turn.emit(dict(type="text", delta="first  \nsecond"))
        await turn.end_answer()
        phases = ["commentary"] * 3 + ["final_answer"]
        for event, expected in (("item/started", [None] * 4), ("item/completed", phases)):
            self.assertEqual([p["item"]["phase"] for m, p in events
                              if m == event and p["item"]["type"] == "agentMessage"], expected)
        self.assertEqual(turn.turn["items"][-1]["text"], "first  \nsecond")
        from agw.history_page import project_phases
        legacy = deepcopy(turn.turn)
        for i in legacy["items"]:
            if i["type"] == "agentMessage":
                i["phase"] = "final_answer"
        self.assertEqual(project_phases(legacy), turn.turn)
        self.assertEqual(next(i for i in legacy["items"] if i["type"] == "agentMessage")["phase"], "final_answer")
