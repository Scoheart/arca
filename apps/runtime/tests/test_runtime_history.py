import asyncio
import argparse
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agw import runtime_history
from agw import __main__ as agw_cli
from agw.runtime import Binding
from agw.native_history import native_thread_id


def turn(agent, thread, ident, user, answer, *, started=1, status="completed"):
    return {
        "agentId": agent,
        "threadId": thread,
        "turnId": ident,
        "startedAt": started,
        "completedAt": started + 1,
        "status": status,
        "model": "model-a",
        "userText": user,
        "assistantText": answer,
    }


def binding(**overrides):
    return {
        "endpoint": "https://gateway.example/api/agent-gateway",
        "deviceId": "device-synthetic",
        "token": "synthetic-token",
        "accountScope": "550e8400-e29b-41d4-a716-446655440000",
        "hostAccountScope": "a" * 20,
        "hostAccountAgentId": "freehand",
        "allowedAgents": ["freehand", "claude"],
        "cloudOnlyAgents": ["claude"],
        "allowedModels": {"freehand": ["model-a"]},
        "enabled": True,
        "shareContent": True,
        **overrides,
    }


class RuntimeHistoryTests(unittest.TestCase):
    def add_gateway_thread(self, home, agent, account, thread, native, turns):
        directory = home / "sessions" / account / agent
        directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(directory / "index.sqlite")
        db.executescript(
            "CREATE TABLE threads(id TEXT PRIMARY KEY,meta TEXT,native TEXT,archived INTEGER);"
            "CREATE TABLE turns(id TEXT PRIMARY KEY,thread TEXT,client TEXT,body TEXT);"
        )
        db.execute(
            "INSERT INTO threads VALUES(?,?,?,0)",
            (thread, json.dumps({"id": thread, "updatedAt": 2}), native),
        )
        for row in turns:
            db.execute(
                "INSERT INTO turns VALUES(?,?,?,?)",
                (row["id"], thread, None, json.dumps(row)),
            )
        db.commit()
        db.close()

    def test_dry_run_deduplicates_gateway_native_overlap_and_never_returns_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            account = "a" * 20
            local_thread = str(uuid.uuid4())
            gateway_turn = {
                "id": str(uuid.uuid4()),
                "status": "completed",
                "startedAt": 100,
                "completedAt": 101,
                "model": "model-a",
                "items": [
                    {"type": "userMessage", "content": [{"type": "text", "text": "shared question"}]},
                    {"type": "agentMessage", "phase": "final_answer", "text": "shared answer"},
                    {"type": "commandExecution", "command": "do not export"},
                ],
            }
            self.add_gateway_thread(
                home, "freehand", account, local_thread, "native-session", [gateway_turn]
            )
            native_thread = native_thread_id("freehand", "native-session")
            native_turns = [
                turn("freehand", native_thread, str(uuid.uuid4()), "shared question", "shared answer"),
                turn("freehand", native_thread, str(uuid.uuid4()), "new question", "new answer", started=200),
                turn("freehand", native_thread, str(uuid.uuid4()), "shared question", "shared answer", started=300),
            ]
            history = runtime_history.RuntimeHistory(
                home, binding(), native_iter=lambda _agents: iter(native_turns)
            )
            result = history.dry_run()
            agent = result["agents"]["freehand"]
            self.assertEqual(agent["gatewayTurns"], 1)
            self.assertEqual(agent["nativeTurns"], 3)
            self.assertEqual(agent["overlapTurns"], 1)
            self.assertEqual(agent["additionalNativeTurns"], 2)
            self.assertEqual(result["eligibleTurns"], 3)
            self.assertEqual(agent["eligibleTurns"], 3)
            self.assertEqual(agent["eligibleThreads"], 1)
            self.assertEqual(result["eligibleThreads"], 1)
            self.assertNotIn("shared question", str(result))
            self.assertNotIn("shared answer", str(result))
            self.assertNotIn("native-session", str(result))
            self.assertFalse(result["uploaded"])

    def test_sensitive_and_beancount_fields_are_hidden_and_counted(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent_id = "freehand"
            thread = str(uuid.uuid4())
            records = [
                turn(agent_id, thread, str(uuid.uuid4()), "password=do-not-send", "ok"),
                turn(agent_id, thread, str(uuid.uuid4()), "2026-01-01 open Assets:Bank USD", "ok"),
                turn(agent_id, thread, str(uuid.uuid4()), "safe question", "safe answer"),
                turn(agent_id, thread, str(uuid.uuid4()), "long question " * 500, "long answer " * 500, started=4),
                {**turn(agent_id, thread, str(uuid.uuid4()), "another safe question", "another safe answer", started=5), "model": "Bearer synthetic-private-token"},
            ]
            history = runtime_history.RuntimeHistory(
                Path(temporary), binding(allowedAgents=[agent_id], cloudOnlyAgents=[]),
                native_iter=lambda _agents: iter(records),
            )
            result = history.dry_run()
            summary = result["agents"][agent_id]
            self.assertEqual(summary["filteredCredentialFields"], 2)
            self.assertEqual(summary["filteredBeancountFields"], 1)
            self.assertEqual(result["eligibleTurns"], 5)
            self.assertNotIn("do-not-send", str(result))
            self.assertNotIn("Assets:Bank", str(result))
            batches, _ = history._plan()
            wire = [item for batch in batches for item in batch["turns"]]
            credential = next(item for item in wire if item.get("assistantText") == "ok" and item.get("userText") == "[已隐藏敏感内容]")
            self.assertEqual(credential["assistantText"], "ok")
            beancount = next(item for item in wire if item.get("userText") == "[已隐藏敏感内容]" and item.get("assistantText") == "ok" and item is not credential)
            self.assertEqual(beancount["userText"], "[已隐藏敏感内容]")
            self.assertEqual(next(item for item in wire if item.get("userText") == "safe question")["assistantText"], "safe answer")
            long = next(item for item in wire if isinstance(item.get("userText"), str) and len(item["userText"]) > 4000)
            self.assertEqual(long["model"], "model-a")
            model = next(item for item in wire if item.get("userText") == "another safe question")
            self.assertEqual(model["model"], "[已隐藏敏感内容]")

    def test_dry_run_rejects_unbound_or_content_sharing_disabled_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            for value in (binding(enabled=False), binding(shareContent=False)):
                history = runtime_history.RuntimeHistory(Path(temporary), value)
                with self.assertRaisesRegex(ValueError, "enabled.*content"):
                    history.dry_run()

    def test_eligible_thread_summary_deduplicates_real_thread_ids_and_counts_per_agent(self):
        shared_thread_id = str(uuid.uuid4())
        source = [
            turn(agent, shared_thread_id, str(uuid.uuid4()), "q", "a")
            for agent in ("freehand", "claude")
        ]
        result = runtime_history.RuntimeHistory(
            Path(tempfile.gettempdir()),
            binding(),
            native_iter=lambda _agents: iter(source),
        ).dry_run()
        self.assertEqual(result["eligibleThreads"], 1)
        self.assertEqual(result["agents"]["freehand"]["eligibleThreads"], 1)
        self.assertEqual(result["agents"]["claude"]["eligibleThreads"], 1)
        self.assertEqual(result["agents"]["freehand"]["eligibleTurns"], 1)
        self.assertEqual(result["agents"]["claude"]["eligibleTurns"], 1)

    def test_history_upload_requires_explicit_consent(self):
        async def run():
            with tempfile.TemporaryDirectory() as temporary:
                client = AsyncMock()
                history = runtime_history.RuntimeHistory(
                    Path(temporary), binding(), native_iter=lambda _agents: iter(())
                )
                with self.assertRaises(PermissionError):
                    await history.upload(client=client)
                client.post.assert_not_awaited()

        asyncio.run(run())

    def test_batch_plan_keeps_one_thread_and_enforces_count_and_utf8_limits(self):
        thread = str(uuid.uuid4())
        turns = [
            turn("freehand", thread, str(uuid.uuid4()), "你" * 3000, "好" * 3000, started=i + 1)
            for i in range(101)
        ]
        batches, oversized = runtime_history.build_batches("freehand", turns)
        self.assertEqual(oversized, 0)
        self.assertEqual(sum(len(batch["turns"]) for batch in batches), 101)
        self.assertTrue(all(len(batch["turns"]) <= 100 for batch in batches))
        self.assertTrue(all(batch["threadId"] == thread for batch in batches))
        self.assertTrue(
            all(len(json.dumps(batch, ensure_ascii=False, separators=(",", ":")).encode()) <= 1_048_576 for batch in batches)
        )
        huge = turn("freehand", thread, str(uuid.uuid4()), "x" * 1_100_000, "answer")
        batches, oversized = runtime_history.build_batches("freehand", [huge])
        self.assertEqual(batches, [])
        self.assertEqual(oversized, 1)


class RuntimeHistoryClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_cli_upload_requires_live_matching_runtime_and_explicit_flag(self):
        # CLI history must not pick up a real operator config or another test's HOME.
        self.enterContext(patch.object(agw_cli, "Config", return_value=SimpleNamespace(
            profiles={"echo-a": object()}
        )))
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            Binding(home / "runtime-binding.json").save(binding())
            args = SimpleNamespace(
                command="runtime", action="history", dry_run=False, upload=True, agent=None
            )
            good_status = {
                "bound": True,
                "connected": True,
                "deviceId": "device-synthetic",
                "hostAccountValidated": True,
                "cloudOnlyErrors": {},
            }
            output = io.StringIO()
            with (
                patch.object(agw_cli, "HOME", home),
                patch.object(agw_cli, "command", new=AsyncMock(return_value=good_status)) as command,
                patch.object(runtime_history.RuntimeHistory, "upload", new=AsyncMock(return_value={"uploaded": True})) as upload,
                contextlib.redirect_stdout(output),
            ):
                await agw_cli.cli(args)
            command.assert_awaited_once_with("runtime-status")
            upload.assert_awaited_once_with(consent=True)
            self.assertNotIn("synthetic-token", output.getvalue())

            for bad_status in (
                {**good_status, "connected": False},
                {**good_status, "hostAccountValidated": False},
                {**good_status, "deviceId": "another-device"},
                {**good_status, "cloudOnlyErrors": {"profile": "account_mismatch"}},
            ):
                upload.reset_mock()
                with (
                    patch.object(agw_cli, "HOME", home),
                    patch.object(agw_cli, "command", new=AsyncMock(return_value=bad_status)),
                    patch.object(runtime_history.RuntimeHistory, "upload", new=AsyncMock()) as blocked_upload,
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertRaisesRegex(RuntimeError, "connected.*account"),
                ):
                    await agw_cli.cli(args)
                blocked_upload.assert_not_awaited()

    def test_history_cli_mode_is_required_and_mutually_exclusive(self):
        parser = argparse.ArgumentParser()
        agw_cli.add_history_arguments(parser)
        self.assertTrue(parser.parse_args(["--dry-run"]).dry_run)
        self.assertTrue(parser.parse_args(["--upload"]).upload)
        with self.assertRaises(SystemExit):
            parser.parse_args([])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--dry-run", "--upload"])

    async def test_upload_uses_bound_bearer_without_following_redirects(self):
        requests = []
        redirect = False

        async def handle(reader, writer):
            nonlocal redirect
            header = await reader.readuntil(b"\r\n\r\n")
            lines = header.decode("latin1").split("\r\n")
            method, path, _version = lines[0].split(" ", 2)
            headers = {
                key.lower(): value.strip()
                for key, _, value in (
                    line.partition(":") for line in lines[1:] if ":" in line
                )
            }
            body = await reader.readexactly(int(headers.get("content-length", "0")))
            requests.append((method, path, headers, json.loads(body)))
            if redirect:
                response = b"HTTP/1.1 302 Found\r\nLocation: /moved\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            else:
                payload = b'{"accepted":1,"alreadyPresent":0,"conflicts":0}'
                response = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(payload)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + payload
                )
            writer.write(response)
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            source = turn(
                "freehand", str(uuid.uuid4()), str(uuid.uuid4()), "safe user", "safe answer"
            )
            history = runtime_history.RuntimeHistory(
                Path(tempfile.gettempdir()),
                binding(endpoint=f"http://127.0.0.1:{port}/api/agent-gateway"),
                native_iter=lambda _agents: iter([source]),
            )
            result = await history.upload(consent=True)
            self.assertEqual(result["accepted"], 1)
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0][0:2], ("POST", "/api/agent-gateway/runtime/history"))
            self.assertEqual(
                requests[0][2].get("authorization"), "Bearer synthetic-token"
            )
            self.assertEqual(requests[0][3]["version"], 1)
            redirect = True
            with self.assertRaisesRegex(RuntimeError, "rejected"):
                await runtime_history.RuntimeHistoryClient(
                    binding(endpoint=f"http://127.0.0.1:{port}/api/agent-gateway")
                ).post(requests[0][3])
            self.assertEqual(len(requests), 2)
        finally:
            server.close()
            await server.wait_closed()

    async def test_upload_retries_only_transient_failures_in_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = turn(
                "freehand", str(uuid.uuid4()), str(uuid.uuid4()), "safe user", "safe answer"
            )
            history = runtime_history.RuntimeHistory(
                Path(temporary), binding(), native_iter=lambda _agents: iter([source])
            )

            class Client:
                def __init__(self):
                    self.calls = 0

                async def post(self, _body):
                    self.calls += 1
                    if self.calls < 3:
                        raise runtime_history.HistoryTransientError("offline")
                    return {"accepted": 1, "alreadyPresent": 0, "conflicts": 0}

            client = Client()
            result = await history.upload(consent=True, client=client)
            self.assertEqual(client.calls, 3)
            self.assertEqual(result["accepted"], 1)


if __name__ == "__main__":
    unittest.main()
