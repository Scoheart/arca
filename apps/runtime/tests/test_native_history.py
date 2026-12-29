import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from agw.native_history import iter_native_turns, native_history_summary, native_thread_id


class NativeHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home

    def write_jsonl(self, path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def test_projects_pi_turns_and_drops_non_public_blocks(self):
        path = self.home / ".pi/agent/sessions/project/session-a.jsonl"
        self.write_jsonl(path, [
            {"type": "session", "id": "native-a", "timestamp": "2026-12-25T10:00:00Z", "cwd": "/private/project"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": [{"type": "text", "text": "问题正文"}]}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "model": "safe-model", "content": [{"type": "thinking", "thinking": "secret"}, {"type": "text", "text": "不应混入"}]}},
            {"type": "message", "timestamp": "2026-12-25T10:00:03Z", "message": {"role": "assistant", "model": "safe-model", "content": [{"type": "text", "text": "第一段"}]}},
            {"type": "message", "timestamp": "2026-12-25T10:00:04Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "第二段"}]}},
        ])

        turns = list(iter_native_turns(["pi"]))

        self.assertEqual(len(turns), 1)
        turn = turns[0]
        self.assertEqual(turn["agentId"], "pi")
        self.assertEqual(turn["userText"], "问题正文")
        self.assertEqual(turn["assistantText"], "不应混入\n\n第一段\n\n第二段")
        self.assertEqual(turn["model"], "safe-model")
        self.assertEqual(turn["status"], "completed")
        self.assertEqual(turn["startedAt"], 1798192801)
        self.assertLess(turn["startedAt"], turn["completedAt"])
        self.assertNotIn("private/project", repr(turn))

    def test_grok_turn_ids_are_stable_and_metadata_is_not_projected(self):
        root = self.home / ".grok/sessions/grok-native"
        self.write_jsonl(root / "session.json", [
            {"sessionId": "grok-native", "turns": [{"endedAt": 1800000002, "primaryModelId": "grok-safe"}]},
        ])
        self.write_jsonl(root / "transcript.jsonl", [
            {"type": "user", "content": [{"type": "text", "text": "hello"}]},
            {"type": "assistant", "content": "world", "model_id": "grok-safe", "system_prompt": "do not leak"},
        ])

        first = list(iter_native_turns(["grok"]))
        second = list(iter_native_turns(["grok"]))

        self.assertEqual(len(first), 1)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["userText"], "hello")
        self.assertEqual(first[0]["assistantText"], "world")
        self.assertNotIn("private/work", repr(first[0]))
        self.assertNotIn("system_prompt", repr(first[0]))
        self.assertRegex(first[0]["threadId"], r"^[0-9a-f-]{36}$")
        self.assertRegex(first[0]["turnId"], r"^[0-9a-f-]{36}$")

    def test_gemini_jsonl_public_messages_are_supported(self):
        self.write_jsonl(self.home / ".gemini/tmp/project/chats/session-sample.jsonl", [
            {"type": "session", "sessionId": "gemini-native"},
            {"type": "user", "timestamp": "2026-12-25T10:00:01Z", "content": "question"},
            {"type": "gemini", "timestamp": "2026-12-25T10:00:02Z", "content": "answer", "model": "gemini-safe"},
        ])

        turns = list(iter_native_turns(["gemini"]))

        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["userText"], "question")
        self.assertEqual(turns[0]["assistantText"], "answer")
        self.assertEqual(turns[0]["model"], "gemini-safe")

    def test_unknown_codex_and_symlink_sessions_are_excluded(self):
        self.write_jsonl(self.home / ".pi/agent/sessions/project/normal.jsonl", [
            {"type": "session", "id": "ok", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "hi"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": "hello"}},
        ])
        outside = self.write_jsonl(self.home / "outside.jsonl", [
            {"type": "session", "id": "link", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "hi"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": "hello"}},
        ])
        link = self.home / ".pi/agent/sessions/project/linked.jsonl"
        link.symlink_to(outside)

        self.assertEqual(list(iter_native_turns(["codex", "unknown"])), [])
        self.assertEqual(len(list(iter_native_turns(["pi"]))), 1)
        summary = native_history_summary(["pi", "grok", "codex", "unknown"])
        self.assertNotIn(str(self.home), repr(summary))
        self.assertNotIn("outside.jsonl", repr(summary))
        self.assertGreaterEqual(summary["excluded"]["unsupported_agent"], 2)

    def test_child_test_automation_and_tool_messages_are_excluded(self):
        self.write_jsonl(self.home / ".pi/agent/sessions/subagents/child.jsonl", [
            {"type": "session", "id": "child", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "private"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": "private"}},
        ])
        self.write_jsonl(self.home / ".grok/sessions/safe/session.json", [
            {"sessionId": "safe", "turns": [{"endedAt": 1800000002}]},
        ])
        self.write_jsonl(self.home / ".grok/sessions/safe/transcript.jsonl", [
            {"type": "user", "content": [{"type": "text", "text": "question"}]},
            {"type": "tool_result", "content": "sensitive tool result"},
            {"type": "assistant", "content": "answer"},
        ])

        turns = list(iter_native_turns(["pi", "grok"]))

        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["assistantText"], "answer")

    def test_mixed_content_keeps_visible_text_and_drops_non_text_blocks(self):
        self.write_jsonl(self.home / ".pi/agent/sessions/project/mixed.jsonl", [
            {"type": "session", "id": "mixed", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": [{"type": "text", "text": "with attachment"}, {"type": "image", "url": "private"}]}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": "must not pair"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:03Z", "message": {"role": "user", "content": "plain question"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:04Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "visible"}, {"type": "tool_use", "name": "private"}]}},
        ])

        turns = list(iter_native_turns(["pi"]))
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0]["userText"], "with attachment")
        self.assertEqual(turns[0]["assistantText"], "must not pair")
        self.assertEqual(turns[1]["assistantText"], "visible")
        self.assertNotIn("private", repr(turns))

    def test_qoder_and_qwen_project_real_transcript_shapes(self):
        self.write_jsonl(self.home / ".qoder/projects/demo/session.jsonl", [
            {"type": "session_meta", "sessionId": "qoder-native", "data": {"root": "/private"}},
            {"type": "user", "sessionId": "qoder-native", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "Qoder question"}},
            {"type": "assistant", "sessionId": "qoder-native", "timestamp": "2026-12-25T10:00:02Z", "isSidechain": False, "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "hidden"}, {"type": "text", "text": "Qoder answer"}], "model": "qoder-safe"}},
        ])
        self.write_jsonl(self.home / ".qwen/projects/demo/chats/session.jsonl", [
            {"type": "system", "sessionId": "qwen-native", "timestamp": "2026-12-25T10:00:00Z", "systemPayload": "hidden instructions"},
            {"type": "user", "sessionId": "qwen-native", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "Qwen question"}},
            {"type": "assistant", "sessionId": "qwen-native", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "model", "content": "Qwen answer", "model": "qwen-safe"}},
        ])

        turns = list(iter_native_turns(["qoder", "qwen"]))
        self.assertEqual([(t["agentId"], t["userText"], t["assistantText"]) for t in turns], [
            ("qoder", "Qoder question", "Qoder answer"),
            ("qwen", "Qwen question", "Qwen answer"),
        ])
        self.assertNotIn("hidden", repr(turns))

    def test_grok_synthetic_and_system_turns_are_not_projected(self):
        self.home.joinpath(".grok/sessions/grok-main/session.json").parent.mkdir(parents=True, exist_ok=True)
        self.home.joinpath(".grok/sessions/grok-main/session.json").write_text(json.dumps({
            "sessionId": "grok-main", "updatedAt": "2026-12-25T10:00:04Z",
            "turns": [
                {"endedAt": "2026-12-25T10:00:02Z", "primaryModelId": "grok-safe"},
                {"endedAt": "2026-12-25T10:00:04Z", "primaryModelId": "grok-safe"},
            ],
        }), encoding="utf-8")
        self.write_jsonl(self.home / ".grok/sessions/grok-main/transcript.jsonl", [
            {"type": "system", "content": "hidden system context"},
            {"type": "user", "content": [{"type": "text", "text": "visible question one"}, {"type": "image", "url": "private"}]},
            {"type": "reasoning", "summary": "hidden"},
            {"type": "assistant", "content": "visible answer one", "tool_calls": [{"name": "private tool"}]},
            {"type": "user", "content": "automated prompt", "synthetic_reason": "internal"},
            {"type": "assistant", "content": "automated reply"},
            {"type": "user", "content": "visible question two"},
            {"type": "assistant", "content": "visible answer two"},
            {"type": "tool_result", "content": "private tool output"},
        ])

        turns = list(iter_native_turns(["grok"]))
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0]["userText"], "visible question one")
        self.assertEqual(turns[0]["assistantText"], "visible answer one")
        self.assertEqual(turns[1]["userText"], "visible question two")
        self.assertEqual(turns[1]["assistantText"], "visible answer two")
        self.assertNotIn("automated", repr(turns))
        self.assertNotIn("private", repr(turns))

    def test_private_channel_phase_and_nested_hidden_flags_are_rejected(self):
        self.write_jsonl(self.home / ".pi/agent/sessions/project/private.jsonl", [
            {"type": "session", "id": "private-native", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "question"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "channel": "analysis", "content": "plain-text private reasoning"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:03Z", "message": {"role": "assistant", "meta": {"phase": "internal", "hidden": True}, "content": "secret"}},
            {"type": "message", "timestamp": "2026-12-25T10:00:04Z", "message": {"role": "assistant", "channel": "final", "content": "public answer"}},
        ])

        turns = list(iter_native_turns(["pi"]))
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["assistantText"], "public answer")
        self.assertNotIn("reasoning", repr(turns[0]))
        self.assertNotIn("secret", repr(turns[0]))

    def test_native_thread_id_helper_matches_projected_native_session_id(self):
        self.write_jsonl(self.home / ".pi/agent/sessions/project/id.jsonl", [
            {"type": "session", "id": "native-preferred", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "id": "row-id-must-not-win", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": "question"}},
            {"type": "message", "id": "another-row-id", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": "answer"}},
        ])

        turn = list(iter_native_turns(["pi"]))[0]
        self.assertEqual(turn["threadId"], native_thread_id("pi", "native-preferred"))
        self.assertNotEqual(turn["threadId"], native_thread_id("pi", "row-id-must-not-win"))

    def test_antigravity_projects_only_indexed_main_visible_transcript(self):
        root = self.home / ".gemini/antigravity-cli"
        conversations = root / "conversations"
        conversations.mkdir(parents=True)
        (conversations / "main-id.db").touch()
        (conversations / "child-id.db").touch()
        index = root / "conversation_summaries.db"
        db = sqlite3.connect(index)
        db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, parent_conversation_id TEXT, nesting_depth INTEGER)")
        db.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?)", [
            ("main-id", None, 0),
            ("child-id", "main-id", 1),
        ])
        db.commit()
        db.close()
        self.write_jsonl(root / "transcripts/main-id/transcript_full.jsonl", [
            {"type": "SYSTEM_MESSAGE", "created_at": "2026-12-25T10:00:00Z", "content": "hidden system"},
            {"type": "USER_INPUT", "created_at": "2026-12-25T10:00:01Z", "status": "done", "content": "question", "media": [{"private": "attachment"}]},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-25T10:00:02Z", "status": "done", "content": "visible answer", "thinking": "hidden analysis", "tool_calls": [{"private": "tool"}]},
            {"type": "EPHEMERAL_MESSAGE", "created_at": "2026-12-25T10:00:03Z", "content": "not visible"},
        ])
        self.write_jsonl(root / "transcripts/child-id/transcript_full.jsonl", [
            {"type": "USER_INPUT", "created_at": "2026-12-25T10:00:01Z", "content": "child"},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-25T10:00:02Z", "content": "child answer"},
        ])

        turns = list(iter_native_turns(["antigravity"]))

        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["threadId"], native_thread_id("antigravity", "main-id"))
        self.assertEqual(turns[0]["userText"], "question")
        self.assertEqual(turns[0]["assistantText"], "visible answer")
        self.assertNotIn("hidden", repr(turns[0]))
        self.assertNotIn("child", repr(turns[0]))

    def test_long_public_text_is_not_truncated_at_one_megabyte(self):
        public = "长" * 1_100_000
        self.write_jsonl(self.home / ".pi/agent/sessions/project/long.jsonl", [
            {"type": "session", "id": "long-native", "timestamp": "2026-12-25T10:00:00Z"},
            {"type": "message", "timestamp": "2026-12-25T10:00:01Z", "message": {"role": "user", "content": [{"type": "text", "text": public}, {"type": "image", "data": "hidden"}]}},
            {"type": "message", "timestamp": "2026-12-25T10:00:02Z", "message": {"role": "assistant", "content": [{"type": "text", "text": public}, {"type": "toolCall", "name": "hidden"}]}},
        ])

        turn = list(iter_native_turns(["pi"]))[0]
        self.assertEqual(len(turn["userText"]), len(public))
        self.assertEqual(len(turn["assistantText"]), len(public))

    def test_summary_reports_only_aggregate_support_and_exclusions(self):
        summary = native_history_summary(["pi", "grok", "codex"])

        self.assertEqual(summary["supportedAgents"], ["grok", "pi"])
        self.assertEqual(summary["turnCount"], 0)
        self.assertEqual(summary["excluded"]["unsupported_agent"], 1)
        self.assertEqual(summary["excluded"]["no_safe_standard_history_directory"], 2)
        self.assertNotIn(str(self.home), repr(summary))


if __name__ == "__main__":
    unittest.main()
