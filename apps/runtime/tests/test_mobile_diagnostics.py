"""Mobile history, command framing and content-free persisted diagnostics."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from agw import diagnostics, dispatch, host_ops
from agw.journal import Journal, NotificationTrace
from agw.turn import Turn
from agw.workspace import Workspace


class MobileDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.journal = Journal(self.home, {"pi": object()})

    async def test_absent_resources_have_client_recognizable_but_private_errors(self):
        class Host:
            closed = False
            async def dispatch(self, conn, method, params, delivery):
                if method == "thread/read":
                    raise ValueError("Unknown thread")
                if params.get("path") == "/private-path/parent":
                    raise NotADirectoryError(20, "private-error", params["path"])
                raise FileNotFoundError(2, "private-error", params["path"])

        uid = "01984de2-8f74-7c91-a3b2-5c5e937cf318"
        replies = []
        async def reply(msg):
            replies.append(msg["error"])

        for method, params in [
            ("thread/read", {"threadId": uid}),
            ("thread/read", {"threadId": "private-input"}),
            ("fs/getMetadata", {"path": "/private-path/AGENTS.md"}),
            ("fs/getMetadata", {"path": "/private-path/parent"}),
        ]:
            trace = self.journal.log("pi", method)
            token = diagnostics.begin(trace, 0)
            try:
                trace["code"] = await dispatch.handle(Host(), reply, dict(
                    id=1, method=method, params=params), trace=trace)
            finally:
                diagnostics.CURRENT.reset(token)
        self.assertEqual(replies[0], {"code": -32600, "message": "thread not loaded: " + uid})
        self.assertNotIn("private", str(replies))
        self.assertEqual(replies[2]["code"], -32603)
        self.assertEqual(replies[2]["message"], "No such file or directory (os error 2)")
        self.assertEqual(replies[3], {"code": -32603, "message": "Not a directory (os error 20)"})
        await self.journal.sync()
        rows = await Journal(self.home, {"pi": object()}).query(agent="pi")
        self.assertEqual(rows[0]["protocol"]["threadKey"], "uuid7")
        self.assertEqual(rows[2]["protocol"]["pathKind"], "instructions")
        self.assertNotIn(uid, self.journal.path.read_text())
        self.assertNotIn("private", self.journal.path.read_text())

    async def test_probe_sequence_is_local_and_content_free(self):
        probes = diagnostics.ProbeSequence()
        def observe(method, now, seq=probes, **params):
            row = {}
            seq.observe(row, method, params, now)
            return row.get("protocol", {})

        observe("initialize", 0, clientInfo={"name": "codex_desktop", "version": "private"})
        self.assertEqual(observe("threadSection/list", 1)["clientKind"], "desktop")
        self.assertTrue(observe("thread/read", 2, includeTurns=False)["afterSectionList"])
        self.assertFalse(observe("thread/read", 2, includeTurns=True).get("afterSectionList"))
        self.assertFalse(observe("thread/read", 2, diagnostics.ProbeSequence()).get("afterSectionList"))
        self.assertFalse(observe("thread/read", 30).get("afterSectionList"))
        observe("fs/getMetadata", 31, path="/private/a/b")
        self.assertTrue(observe("fs/getMetadata", 32, path="/private/a")["parentProbe"])
        self.assertFalse(observe("fs/getMetadata", 33, path="/private/b").get("parentProbe"))
        self.assertNotIn("private", str(vars(probes)))

    async def test_tool_status_without_payload(self):
        trace = NotificationTrace(self.journal.log, "pi")
        for kind in ("mcpToolCall", "dynamicToolCall"):
            trace.record(dict(method="item/completed", params={"item": dict(
                type=kind, arguments={"private": "private"}, status="failed", durationMs=26,
                error={"message": "MCP upstream rate limited (HTTP 429): private"},
            )}), "sent")
        await self.journal.sync()
        rows = await Journal(self.home, {"pi": object()}).query(agent="pi")
        self.assertEqual(rows[0]["stage"], "mcpToolCall")
        self.assertEqual(rows[0]["protocol"]["toolFailure"], "rateLimited")
        self.assertEqual(rows[1]["toolStatus"], "failed")
        self.assertNotIn("private", str(rows))

    async def test_process_exit_logs_only_status_and_cap(self):
        trace = NotificationTrace(self.journal.log, "pi")
        trace.record(dict(method="process/exited", params={
            "exitCode": 128, "stdout": "private", "stderrCapReached": True}), "sent")
        await self.journal.sync()
        rows = await self.journal.query(agent="pi")
        self.assertEqual(rows[0]["protocol"], {"exitOk": False, "capped": True})
        self.assertNotIn("private", self.journal.path.read_text())

    async def test_history_after_restart_is_bounded_and_private(self):
        row = self.journal.log("pi", "thread/items/list")
        token = diagnostics.begin(row, 1)
        try:
            diagnostics.request_detail("thread/items/list", {
                "threadId": "private-thread", "turnId": "private-turn",
                "cursor": "at:item:private-key", "sortDirection": "desc", "limit": 100,
            })
            diagnostics.result_detail("thread/items/list", {}, {"data": [{"text": "private-text"}]})
            diagnostics.failure_detail(ValueError("Invalid cursor private-error"))
            row["protocol"].update(command="private-command", timeoutMs=True,
                                   historyMode="private-mode", hasCwd="private-path")
        finally:
            diagnostics.CURRENT.reset(token)
        await self.journal.sync()
        restored = Journal(self.home, {"pi": object()})
        results = await restored.query(agent="pi")
        self.assertEqual(len(results), 1)
        self.assertNotIn("private", json.dumps(results))
        details = results[0]["protocol"]
        self.assertEqual(details["cursorKind"], "head")
        self.assertEqual(details["itemCount"], 1)
        self.assertEqual(details["scope"], "turn")
        self.assertEqual(details["failure"], "cursor")
        self.assertNotIn("timeoutMs", details)
        self.assertNotIn("private", self.journal.path.read_text())

    async def test_metadata_fork_logging_distinguishes_copied_and_returned_turns(self):
        row = self.journal.log("pi", "thread/fork")
        token = diagnostics.begin(row, 1)
        try:
            params = {"threadId": "private-source", "excludeTurns": True}
            diagnostics.request_detail("thread/fork", params)
            diagnostics.detail(copiedTurns=9)
            diagnostics.result_detail("thread/fork", params, {"thread": {
                "forkedFromId": "private-source", "parentThreadId": None,
                "preview": "private-preview", "historyMode": "paginated", "turns": [],
            }})
        finally:
            diagnostics.CURRENT.reset(token)
        await self.journal.sync()
        rows = await Journal(self.home, {"pi": object()}).query(agent="pi")
        self.assertNotIn("private", json.dumps(rows))
        d = rows[0]["protocol"]
        self.assertEqual((d["copiedTurns"], d["turnCount"]), (9, 0))
        self.assertTrue(d["isFork"] and d["excludeTurns"])
        self.assertFalse(d["hasParent"])
        self.assertEqual(d["historyMode"], "paginated")

    def test_delta_coalescing_checks_delivery_and_trace(self):
        trace = NotificationTrace(self.journal.log, "pi")
        msg = {"method": "item/reasoning/summaryTextDelta", "params": {"delta": "private"}}
        for _ in range(1000):
            trace.record(msg, "sent")
        trace.record(msg, "sendFailed")
        token = diagnostics.begin({}, 0)
        try:
            trace.record(msg, "sendFailed")
        finally:
            diagnostics.CURRENT.reset(token)
        self.assertEqual(len(self.journal.rows), 3)
        self.assertEqual(self.journal.rows[0]["chunks"], 1000)
        self.assertNotIn("private", str(self.journal.rows))

    async def test_mcp_tool_stages(self):
        async def notify(*args, **kw):
            pass
        stages = []
        host = SimpleNamespace(
            profile=SimpleNamespace(key="pi", options={}), cfg=SimpleNamespace(),
            store=SimpleNamespace(save_turn=lambda _: None), notify=notify,
            on_timing=lambda agent, event, elapsed: stages.append(event),
        )
        turn = Turn(host, dict(id="test", cwd=str(self.home)), None, None, "probe")
        for ok in (True, False):
            await turn.emit(dict(type="tool_start", name="mcp__omni__private", id="1", command="{}"))
            await turn.emit(dict(type="tool_end", id="1", ok=ok))
        self.assertEqual([s for s in stages if s.startswith("omni/")],
                         ["omni/started","omni/completed","omni/started","omni/failed"])

    async def test_mobile_home_is_framed_without_shell_or_environment(self):
        class Host:
            profile = SimpleNamespace(root=self.home)
            workspace = SimpleNamespace(project=Workspace(self.home))
        host = Host()
        events = []
        async def conn(m):
            events.append(m)
        wrapper = ["/bin/sh", "-c", r"""printf '\0'; exec "$@" """, "probe", "/bin/sh", "-lc"]
        params = dict(command=wrapper+['cd "$HOME" && pwd -P'], cwd="/", processId="p",
                      streamStdoutStderr=True, outputBytesCap=4097, timeoutMs=20000,
                      env={"HOME":"/private", "PATH":"private"})
        with patch("asyncio.create_subprocess_exec", side_effect=AssertionError("unexpected command")):
            res = await host_ops._exec(host, conn, params)
            self.assertEqual(res, {"exitCode":0, "stdout":"", "stderr":""})
            self.assertEqual(base64.b64decode(events[0]["params"]["deltaBase64"]),
                             b"\0"+str(self.home).encode()+b"\n")
            for unsafe in ('cd / && pwd -P', 'echo "$HOME"; whoami', 'ls /private'):
                with self.assertRaises(ValueError):
                    await host_ops._exec(host, conn, dict(params, command=wrapper+[unsafe]))
        probe = dict(command=["/bin/sh", "-c", """printf '%s' "$HOME" """], cwd="/")
        self.assertEqual(host_ops._desktop_probe(host, probe)[0][-1], str(self.home))
        self.assertIsNone(host_ops._desktop_probe(host, dict(probe, command=["/bin/sh","-c","pwd; id"])))

    async def test_notification_labels_survive_without_content(self):
        trace = NotificationTrace(self.journal.log, "pi")
        for method, phase in (("item/started", None), ("item/completed", "commentary")):
            trace.record(dict(method=method, params=dict(item=dict(
                type="agentMessage", text="private\n", phase=phase))), "sent")
        trace.record(dict(method="item/started", params={"item": {"type": "reasoning"}}), "sent")
        trace.record(dict(method="thread/goal/updated", params={"goal": "private"}), "sent")
        trace.record(dict(method="turn/completed", params={"turn": {"status": "completed"}}), "sent")
        await self.journal.sync()
        rows = await Journal(self.home, {"pi": object()}).query(agent="pi")
        self.assertNotIn("private", str(rows))
        self.assertEqual([r.get("protocol", {}).get("phase") for r in rows[:2]], ["pending", "commentary"])
        self.assertTrue(rows[1]["protocol"]["trailingNewline"])
        self.assertEqual(rows[2]["stage"], "reasoning")
        self.assertEqual(rows[3]["event"], "thread/goal/updated")
        self.assertEqual(rows[4]["protocol"]["turnState"], "completed")

    async def test_context_only_logs_last_and_window(self):
        trace = NotificationTrace(self.journal.log, "pi")
        trace.record(dict(method="thread/tokenUsage/updated", params={"tokenUsage": {
            "modelContextWindow": 262144, "last": {"totalTokens": 1234},
            "total": {"totalTokens": 6789}, "extra": "private"}}), "sent")
        await self.journal.sync()
        rows = await self.journal.query(agent="pi")
        self.assertEqual(rows[0]["protocol"], {"contextWindow": 262144, "contextTokens": 1234})
        self.assertNotIn("private", str(rows))

    async def test_desktop_probe_with_open_stdin_is_bounded(self):
        class Host:
            profile = SimpleNamespace(root=self.home)
            workspace = SimpleNamespace(project=Workspace(self.home))
        host = Host()
        rows = []
        async def conn(msg):
            rows.append(msg)
        p = dict(command=["/bin/sh", "-c", """printf '%s' "$HOME" """], cwd="/",
                 streamStdin=True, streamStdoutStderr=True, processHandle="h",
                 timeoutMs=10000, outputBytesCap=16384)
        entry = await host_ops._spawn(host, conn, p)
        await entry["task"]
        self.assertEqual(rows[-1]["method"], "process/exited")
        self.assertEqual(rows[-1]["params"]["exitCode"], 0)
        self.assertEqual(base64.b64decode(rows[0]["params"]["deltaBase64"]), str(self.home).encode())
        for script in ("pwd; id", "printf foo", "bash -c pwd"):
            with self.assertRaises(ValueError):
                await host_ops._spawn(host, conn, dict(p, command=["/bin/sh", "-c", script]))
