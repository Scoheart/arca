import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from agw.backend import Context, LoginRequired
from agw import cli_backends as cli


FAKE = """
import json, os, sys, time
def record(value):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps(value) + "\\n")
def emit(value):
    print(json.dumps(value), flush=True)
record({"argv": sys.argv[1:], "pid": os.getpid()})
mode = os.environ.get("FAKE_MODE", "normal")
if mode == "login":
    emit({"event":"result","result":{"status":"ERROR","error":"authentication failed: secret"}})
    sys.exit(1)
sid = sys.argv[sys.argv.index("--conversation") + 1] if "--conversation" in sys.argv and mode != "mismatch" else "conversation-test"
emit({"event": "init", "conversation_id": sid, "init": {"permission_mode": "request-review"}})
for line in sys.stdin:
    msg = json.loads(line)
    record({"input": msg})
    if mode == "eof":
        sys.exit(2)
    if mode == "denied":
        print("Permission denied: secret. See permissions.allow", file=sys.stderr, flush=True)
        emit({"event":"result","result":{"conversation_id":sid,"status":"SUCCESS","response":"done"}})
        continue
    if mode == "delayed-diagnostic":
        emit({"event":"result","result":{"conversation_id":sid,"status":"SUCCESS","response":"done"}})
        if msg["message"]["content"] == "first":
            time.sleep(0.01)
            print("Permission denied: secret", file=sys.stderr, flush=True)
        else:
            print("ordinary diagnostic", file=sys.stderr, flush=True)
        continue
    if mode == "hang":
        time.sleep(60)
    if mode == "error":
        emit({"event": "result", "result": {"conversation_id": sid, "status": "ERROR", "response": ""}})
        continue
    def step(**kw):
        emit({"event": "step_update", "step_update": dict(conversation_id=sid, **kw)})
    step(step_index=0, state="DONE", step_type="user_input", text_delta="user echo")
    step(step_index=1, state="ACTIVE", step_type="agent_thought", text_delta="private thought")
    step(step_index=2, state="ACTIVE", step_type="tool", tool_name="run_command",
         tool_info={"name":"run_command","parameters":{"CommandLine":"echo test"}})
    step(step_index=2, state="ACTIVE", step_type="tool", tool_name="run_command",
         tool_info={"name":"run_command","parameters":{"CommandLine":"echo test"}})
    step(step_index=2, state="DONE", step_type="tool", tool_name="run_command",
         tool_info={"name":"run_command","output":"failed","error":{"type":"test","message":"failed"}})
    if mode == "fallback":
        emit({"event":"result","result":{"conversation_id":sid,"status":"SUCCESS","response":"fallback"}})
    else:
        step(step_index=3, state="ACTIVE", step_type="agent_response", text_delta="hello")
        step(step_index=3, state="DONE", step_type="agent_response", text_delta=" world")
        emit({"event":"result","result":{"conversation_id":sid,"status":"SUCCESS","response":"hello world"}})
"""


class AntigravityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.command = self.root / "fake-agy"
        self.command.write_text("#!" + sys.executable + "\n" + FAKE)
        self.command.chmod(0o700)
        self.log = self.root / "records.jsonl"
        self.events = []

    def backend(self, mode="normal", model="", session_id=None):
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_MODE": mode,
        }
        ctx = Context(
            "antigravity",
            self.root,
            self.root,
            str(self.command),
            env,
            model=model,
            session_id=session_id,
        )
        backend = cli.create(ctx)
        self.addAsyncCleanup(backend.close)
        return backend

    async def emit(self, event):
        self.events.append(event)

    async def approve(self, event):
        self.fail("No approval should be silently granted")

    async def run_turn(self, backend, prompt):
        await asyncio.wait_for(backend.run(prompt, self.emit, self.approve), 5)

    def records(self):
        return [json.loads(s) for s in self.log.read_text().splitlines()]

    async def test_interleaved_native_steps_with_late_details_and_failed_pty(self):
        backend = self.backend(session_id="local")
        stream = asyncio.StreamReader()

        def step(index, state, **info):
            data = dict(
                step_type="tool",
                step_index=index,
                state=state,
                tool_info=info,
                duration_seconds=0.123,
            )
            stream.feed_data(
                (
                    json.dumps(dict(event="step_update", step_update=data)) + "\n"
                ).encode()
            )

        step(1, "ACTIVE", name="search_web")
        step(2, "ACTIVE", name="run_command", parameters={"CommandLine": "pwd"})
        step(1, "ACTIVE", parameters={"query": "local search"})
        step(
            2,
            "DONE",
            output="Command failed to run: failed to create PTY: private-detail",
        )
        step(2, "DONE", output="duplicate")
        step(1, "DONE", parameters={"domain": "example.org"})
        step(3, "DONE", name="run_command", exit_code=7)
        stream.feed_data(b'{"event":"result","result":{"status":"SUCCESS"}}\n')
        stream.feed_eof()
        await backend._turn(stream, self.emit)
        ends = [e for e in self.events if e["type"] == "tool_end"]
        self.assertEqual([e["id"] for e in ends], ["2", "1", "3"])
        self.assertFalse(ends[0]["ok"])
        self.assertIsNone(ends[0]["exitCode"])
        self.assertNotIn("private-detail", json.dumps(self.events))
        self.assertEqual(ends[1]["durationMs"], 123)
        self.assertEqual(ends[1]["name"], "search_web")
        self.assertEqual(ends[1]["parameters"]["domain"], "example.org")
        self.assertEqual(ends[2]["exitCode"], 7)
        updates = [e for e in self.events if e["type"] == "tool_update"]
        self.assertEqual(updates[0]["parameters"]["query"], "local search")

    async def test_stream_and_reuse(self):
        backend = self.backend(model="model-test")
        self.assertEqual(backend.capabilities, frozenset({"resume"}))
        await self.run_turn(backend, "first")
        self.assertIsNotNone(backend.proc)
        pid = backend.proc.pid
        await self.run_turn(backend, "second")
        self.assertEqual(backend.proc.pid, pid)
        records = self.records()
        self.assertEqual(len([r for r in records if "argv" in r]), 1)
        args = records[0]["argv"]
        for flag, value in (
            ("--input-format", "stream-json"),
            ("--output-format", "stream-json"),
            ("--model", "model-test"),
        ):
            self.assertIn(flag, args)
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertFalse(
            any(
                a in args
                for a in ("-p", "--print", "acp", "--dangerously-skip-permissions")
            )
        )
        self.assertEqual(
            [r["input"] for r in records if "input" in r],
            [
                {"event": "user", "message": {"content": "first"}},
                {"event": "user", "message": {"content": "second"}},
            ],
        )
        self.assertEqual(
            "".join(e["delta"] for e in self.events if e["type"] == "text"),
            "hello worldhello world",
        )
        self.assertFalse(
            any(
                "private thought" in str(e) or "user echo" in str(e)
                for e in self.events
            )
        )
        self.assertEqual(sum(e["type"] == "session" for e in self.events), 1)
        self.assertEqual(sum(e["type"] == "tool_start" for e in self.events), 2)
        ends = [e for e in self.events if e["type"] == "tool_end"]
        self.assertEqual(len(ends), 2)
        self.assertTrue(all(not e["ok"] for e in ends))
        sid = next(e["id"] for e in self.events if e["type"] == "session")
        await backend.close()
        resumed = self.backend(model="model-test", session_id=sid)
        await self.run_turn(resumed, "third")
        launches = [r for r in self.records() if "argv" in r]
        self.assertEqual(len(launches), 2)
        resume_args = launches[-1]["argv"]
        self.assertEqual(resume_args[resume_args.index("--conversation") + 1], sid)
        self.assertEqual(resume_args[resume_args.index("--model") + 1], "model-test")
        self.assertNotEqual(resumed.proc.pid, pid)

    async def test_rejects_mismatched_conversation(self):
        backend = self.backend("mismatch", session_id="different-conversation")
        with self.assertRaises(RuntimeError):
            await self.run_turn(backend, "test")
        self.assertIsNone(backend.proc)

    async def test_early_login_failure(self):
        backend = self.backend("login")
        with self.assertRaises(LoginRequired) as caught:
            await self.run_turn(backend, "test")
        self.assertNotIn("secret", str(caught.exception))
        self.assertFalse(self.events)
        self.assertIsNone(backend.proc)

    async def test_stderr_denial_is_visible_but_diagnostics_are_private(self):
        backend = self.backend("denied")
        await self.run_turn(backend, "test")
        self.assertNotIn("secret", str(self.events))
        ends = [e for e in self.events if e["type"] == "tool_end"]
        self.assertEqual([e["ok"] for e in ends], [False])
        self.assertEqual(self.events[-1], {"type": "text", "delta": "done"})

    async def test_result_without_stream(self):
        backend = self.backend("fallback")
        await self.run_turn(backend, "test")
        self.assertEqual(
            "".join(e["delta"] for e in self.events if e["type"] == "text"), "fallback"
        )

    async def test_delayed_diagnostics_do_not_cross_turns(self):
        backend = self.backend("delayed-diagnostic")
        await self.run_turn(backend, "first")
        self.assertEqual(
            [e["ok"] for e in self.events if e["type"] == "tool_end"], [False]
        )
        self.assertNotIn("secret", str(self.events))
        self.events.clear()
        await self.run_turn(backend, "second")
        self.assertEqual(self.events, [{"type": "text", "delta": "done"}])

    async def test_error_and_eof(self):
        for mode in ("error", "eof"):
            with self.subTest(mode=mode):
                backend = self.backend(mode)
                with self.assertRaises(RuntimeError):
                    await self.run_turn(backend, "test")
                self.assertIsNone(backend.proc)

    async def test_cancel(self):
        backend = self.backend("hang")
        task = asyncio.create_task(backend.run("test", self.emit, self.approve))
        try:
            async with asyncio.timeout(5):
                while not self.log.exists() or len(self.records()) < 2:
                    await asyncio.sleep(0.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
            self.assertIsNone(backend.proc)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
