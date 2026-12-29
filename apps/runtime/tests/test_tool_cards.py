"""Synthetic tool-card lifecycle and persistence, with no worker or network."""

import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from agw.diagnostics import CURRENT
from agw.store import Store
from agw.turn import Turn


class ToolCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        self.events = []

        async def notify(key, method, **params):
            self.events.append((method, copy.deepcopy(params)))

        self.host = SimpleNamespace(
            profile=SimpleNamespace(key="synthetic"),
            cfg=SimpleNamespace(),
            notify=notify,
            on_timing=None,
            store=self.store,
        )
        self.meta = {"id": "thread", "cwd": str(self.root)}
        self.store.new(self.meta)
        self.turn = Turn(self.host, self.meta, None, None, "synthetic")
        self.store.begin(self.meta, self.turn.turn, None)

    def cards(self):
        return [
            item
            for item in self.turn.turn["items"]
            if item["type"] == "commandExecution"
        ]

    async def start(self, ident, name, parameters, **extra):
        await self.turn.emit(
            dict(type="tool_start", id=ident, name=name, parameters=parameters, **extra)
        )

    async def end(self, ident, **extra):
        await self.turn.emit(dict(type="tool_end", id=ident, ok=True, **extra))

    async def test_pi_calls_are_not_shell_approvals_and_archive_retains_preview(self):
        from agw import session_archive

        self.host.profile.kind = "pi"
        await self.start("call", "mcp__omni__invoke_tool", {"private": "sensitive"})
        card = self.turn.tools["call"]
        self.assertFalse(card.matches("mcp__omni__invoke_tool"))
        await self.turn.emit(dict(type="tool_delta", id="call", delta="preview"))
        await self.end("call")
        await self.start("code", "codemode", {"code": "sensitive"})
        await self.end("code", output="code result")
        items = session_archive.snapshot(self.turn.turn)["items"][-2:]
        self.assertEqual([i["command"] for i in items], ["mcp__omni__invoke_tool", "codemode"])
        self.assertEqual([i["aggregatedOutput"] for i in items], ["preview", "code result"])
        self.assertNotIn("sensitive", str(items))

    async def test_read_and_search_show_only_allowed_arguments(self):
        await self.start(
            "read",
            "read_file",
            {
                "Path": str(self.root / "src" / "example.py"),
                "StartLine": 12,
                "EndLine": 24,
                "ByteOffset": 7,
                "token": "SECRET_TOKEN",
                "headers": {"Authorization": "SECRET_HEADER"},
                "content": "SECRET_CONTENT",
            },
        )
        await self.end("read", output="visible output", exitCode=0, durationMs=42)
        await self.start(
            "search",
            "search_web",
            json.dumps(
                {
                    "query": "synthetic search",
                    "domain": "example.org",
                    "api_key": "SECRET_KEY",
                }
            ),
        )
        await self.end("search", output="search result")
        read, search = self.cards()
        self.assertIn("src/example.py", read["command"])
        self.assertNotIn(str(self.root), read["command"])
        self.assertIn("12", read["command"])
        self.assertIn("24", read["command"])
        self.assertIn("read", {a["type"] for a in read["commandActions"]})
        self.assertEqual(read.get("exitCode"), 0)
        self.assertEqual(read.get("durationMs"), 42)
        self.assertIn("synthetic search", search["command"])
        self.assertIn("example.org", search["command"])
        self.assertIn("search", {a["type"] for a in search["commandActions"]})
        self.assertNotIn("exitCode", search)
        serialized = json.dumps(self.cards())
        for secret in ("SECRET_TOKEN", "SECRET_HEADER", "SECRET_CONTENT", "SECRET_KEY"):
            self.assertNotIn(secret, serialized)

    async def test_legacy_json_malformed_and_list_files(self):
        await self.turn.emit(
            {
                "type": "tool_start",
                "id": "legacy",
                "command": json.dumps(
                    {"name": "list_dir", "filePath": str(self.root / "src")}
                ),
            }
        )
        await self.end("legacy")
        await self.start("broken", "read_file", "{invalid SECRET_BROKEN")
        await self.end("broken")
        listing, broken = self.cards()
        self.assertIn("listFiles", {a["type"] for a in listing["commandActions"]})
        self.assertNotIn("SECRET_BROKEN", json.dumps(broken))
        self.assertNotIn("exitCode", broken)

    async def test_interleaving_stream_and_persistent_roundtrip(self):
        await self.start("a", "read_file", {"file_path": "first.py"})
        await self.start("b", "read_file", {"file_path": "second.py"})
        await self.turn.emit({"type": "tool_delta", "id": "a", "delta": "one "})
        await self.turn.emit({"type": "tool_delta", "id": "b", "delta": "two"})
        await self.turn.emit({"type": "tool_delta", "id": "a", "delta": "tail"})
        await self.end("b", output="two", exitCode=2)
        await self.end("a")
        first, second = self.cards()
        self.assertEqual(first["aggregatedOutput"], "one tail")
        self.assertEqual(second["aggregatedOutput"], "two")
        self.assertNotIn("second.py", first["command"])
        self.assertNotIn("first.py", second["command"])
        self.assertEqual(second.get("exitCode"), 2)
        self.assertNotIn("exitCode", first)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(second["status"], "failed")
        deltas = [
            params
            for method, params in self.events
            if method == "item/commandExecution/outputDelta"
        ]
        self.assertEqual(
            "".join(x["delta"] for x in deltas if x["itemId"] == first["id"]),
            "one tail",
        )
        self.store.save_turn(self.turn.turn)
        saved = self.store.turns(self.meta["id"])[0]
        self.assertEqual(
            [x for x in saved["items"] if x["type"] == "commandExecution"],
            self.cards(),
        )

    async def test_diagnostic_context_does_not_receive_arguments(self):
        diagnostic = {}
        token = CURRENT.set(diagnostic)
        try:
            turn = Turn(self.host, self.meta, None, None, "synthetic")
            await turn.emit(
                {
                    "type": "tool_start",
                    "id": "synthetic-tool",
                    "name": "search_web",
                    "parameters": {
                        "query": "synthetic query",
                        "headers": {"Authorization": "SECRET_HEADER"},
                    },
                }
            )
            await turn.emit({"type": "tool_end", "id": "synthetic-tool", "ok": False})
        finally:
            CURRENT.reset(token)
        self.assertNotIn("synthetic query", json.dumps(diagnostic))
        self.assertNotIn("SECRET_HEADER", json.dumps(diagnostic))
        self.assertNotIn("synthetic-tool", json.dumps(diagnostic))
        card = next(x for x in turn.turn["items"] if x["type"] == "commandExecution")
        self.assertEqual(card["status"], "failed")

    async def test_late_parameters_redaction_and_unknown_fields(self):
        await self.start("late", "read_file", {})
        await self.turn.emit(
            {
                "type": "tool_update",
                "id": "late",
                "parameters": {
                    "file_path": "late.py",
                    "start_line": 3,
                    "end_line": 8,
                    "contents": "SECRET_CONTENT",
                    "unknown": "SECRET_UNKNOWN",
                },
            }
        )
        await self.end("late")
        await self.start(
            "redacted",
            "search_web",
            {"query": "token=SECRET_TOKEN", "domain": "example.org"},
        )
        await self.end("redacted")
        read, search = self.cards()
        self.assertIn("late.py", read["command"])
        self.assertIn("3", read["command"])
        self.assertIn("8", read["command"])
        self.assertIn("[redacted]", search["command"])
        for secret in ("SECRET_CONTENT", "SECRET_UNKNOWN", "SECRET_TOKEN"):
            self.assertNotIn(secret, json.dumps(self.cards()))

    async def test_split_fields_protected_paths_and_real_shell_syntax(self):
        await self.start("a", "read_file", {"Path": "src/first file.py"})
        await self.turn.emit(
            dict(type="tool_update", id="a", parameters={"StartLine": 4})
        )
        await self.end("a", parameters={"EndLine": 12})
        await self.start("b", "read_file", {"Path": "/user/.ssh/identity"})
        await self.end("b")
        await self.start("c", "bash", {}, command="[ -f file ] && echo yes")
        await self.end("c", exitCode=True)
        read, protected, shell = self.cards()
        self.assertEqual(
            read["command"],
            "read_file 'src/first file.py' --start-line 4 --end-line 12",
        )
        self.assertNotIn("identity", json.dumps(protected))
        self.assertEqual(shell["command"], "[ -f file ] && echo yes")
        self.assertNotIn("exitCode", shell)

    async def test_shell_legacy_json_never_renders_hidden_fields(self):
        await self.turn.emit(
            dict(
                type="tool_start",
                id="a",
                name="bash",
                command='{ "command":"pwd", "env":"PRIVATE_ENV" }',
            )
        )
        await self.end("a")
        self.assertEqual(self.cards()[0]["command"], "pwd")
        self.assertNotIn("PRIVATE_ENV", json.dumps(self.events))

    async def test_approval_matches_original_command_after_display_update(self):
        self.host.listeners = {self.meta["id"]: {"synthetic-connection"}}
        self.host.approvals = {}
        self.host.cfg.approval = 1

        async def connection(message):
            self.assertEqual(message["params"]["itemId"], self.cards()[0]["id"])
            self.host.approvals[message["id"]][1].set_result(True)

        self.turn.conn = connection
        self.host.listeners[self.meta["id"]] = {connection}
        await self.turn.emit(
            {
                "type": "tool_start",
                "id": "read",
                "name": "read_file",
                "command": "read_file",
            }
        )
        await self.turn.emit(
            {
                "type": "tool_update",
                "id": "read",
                "parameters": {"path": "example.py"},
            }
        )
        self.assertTrue(await self.turn.approve({"command": "read_file"}))
        await self.end("read")
        self.assertEqual(len(self.cards()), 1)
        self.assertIn("example.py", self.cards()[0]["command"])
