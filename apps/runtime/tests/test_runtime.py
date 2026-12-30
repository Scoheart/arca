import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from agw import engine, protocol, runtime
from agw.backend import Backend
from agw.config import Profile
from agw.engine import Host
from agw.service import Service


class RuntimeTests(unittest.TestCase):
    def test_multibyte_outbox_batches_fit_utf8_limit_without_dropping_or_reordering(
        self,
    ):
        events = [
            {
                "id": str(uuid.uuid4()),
                "type": "turn",
                "agentId": "echo-a",
                "threadId": f"thread-{index}",
                "turnId": f"turn-{index}",
                "status": "completed",
                "at": "2026-12-26T00:00:00.000Z",
                "userText": "你" * 4000,
                "assistantText": "好" * 4000,
            }
            for index in range(100)
        ]
        receipts = [
            {
                "id": str(uuid.uuid4()),
                "status": "accepted",
                "threadId": f"thread-{index}",
                "turnId": f"turn-{index}",
            }
            for index in range(100)
        ]
        emitted_events, emitted_receipts = [], []
        pending_events, pending_receipts = events, receipts
        while pending_events or pending_receipts:
            body = runtime.sync_body([], 0, pending_events, pending_receipts)
            self.assertLessEqual(len(runtime.dump(body).encode("utf-8")), 1_048_576)
            self.assertTrue(body["events"] or body["receipts"])
            emitted_events.extend(body["events"])
            emitted_receipts.extend(body["receipts"])
            pending_events = pending_events[len(body["events"]) :]
            pending_receipts = pending_receipts[len(body["receipts"]) :]
        self.assertEqual(emitted_events, events)
        self.assertEqual(emitted_receipts, receipts)
        one_event = {"id": str(uuid.uuid4()), "type": "turn"}
        one_receipt = {
            "id": str(uuid.uuid4()),
            "status": "rejected",
            "error": "x" * 100,
        }
        receipt_batch = runtime.sync_body([], 0, [one_event], [one_receipt], limit=200)
        self.assertEqual(receipt_batch["events"], [one_event])
        self.assertEqual(receipt_batch["receipts"], [])
        with self.assertRaisesRegex(RuntimeError, "inventory exceeds"):
            runtime.sync_body([{"name": "好" * 100}], 0, [], [], limit=64)
        exact = runtime.sync_body(
            [], 0, [{"id": str(uuid.uuid4()), "type": "turn"}], []
        )
        exact_size = len(runtime.dump(exact).encode("utf-8"))
        self.assertEqual(
            runtime.sync_body([], 0, exact["events"], [], limit=exact_size), exact
        )

    def test_inventory_availability_requires_an_installed_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "agent"
            executable.write_text("synthetic")
            profile = SimpleNamespace(
                key="local-a", kind="native", label="Local", command=str(executable)
            )
            host = SimpleNamespace(active={})
            binding = {"allowedAgents": ["local-a"], "allowedModels": {}}
            self.assertFalse(
                runtime.local_agent(profile, host, binding, ["m1"], ["resume"])[
                    "available"
                ]
            )
            executable.chmod(0o700)
            self.assertTrue(
                runtime.local_agent(profile, host, binding, ["m1"], ["resume"])[
                    "available"
                ]
            )

    def test_inventory_filters_local_models_and_probes_node_scripts(self):
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "agent.mjs"
            script.write_text("export {}")
            profile = SimpleNamespace(
                key="echo-a", kind="native", label="A", command=str(script)
            )
            host = SimpleNamespace(active={"thread": object()})
            binding = {"allowedAgents": ["echo-a"], "allowedModels": {"echo-a": ["m2"]}}
            with patch("agw.config.binary_path", return_value="/usr/bin/node"):
                self.assertTrue(runtime.profile_available(profile))
            with patch("agw.config.binary_path", return_value=None):
                self.assertFalse(runtime.profile_available(profile))
            self.assertFalse(
                runtime.profile_available(SimpleNamespace(kind="native", command=None))
            )
            self.assertFalse(
                runtime.profile_available(
                    SimpleNamespace(
                        kind="native", command=str(Path(temporary) / "missing")
                    )
                )
            )
            value = runtime.local_agent(
                profile, host, binding, ["m1", "m2"], ["resume", "chat"]
            )
            self.assertEqual(value["models"], ["m2"])
            self.assertEqual(value["active"], 1)
            self.assertTrue(value["enabled"])
            self.assertFalse(
                runtime.local_agent(profile, None, binding, ["m2"], [])["enabled"]
            )

    def test_retired_endpoint_is_never_contacted(self):
        old = "https://gateway.example/api/agent-gateway"
        with self.assertRaises(ValueError):
            runtime.validate_endpoint(old)
        with self.assertRaises(ValueError):
            runtime.SyncClient({"endpoint": old})

    def test_only_https_and_loopback_http_endpoints_are_allowed(self):
        self.assertEqual(
            runtime.validate_endpoint("https://gateway.example/api/agent/v1"),
            "https://gateway.example/api/agent/v1",
        )
        self.assertEqual(
            runtime.validate_endpoint("http://127.0.0.1:8787/api/agent/v1"),
            "http://127.0.0.1:8787/api/agent/v1",
        )
        for url in (
            "http://gateway.example/api/agent/v1",
            "https://user:pass@gateway.example/api/agent/v1",
            "https://gateway.example/api/agent/v1?token=secret",
            "https://gateway.example/api/agent/v1#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                runtime.validate_endpoint(url)

    def test_endpoint_text_and_approval_validation_boundaries(self):
        self.assertEqual(runtime.safe_text(None), "")
        self.assertEqual(runtime.safe_text("x" * 10, 3), "xxx")
        self.assertIsNone(runtime.safe_approval_command(""))
        self.assertIsNone(runtime.safe_approval_command("x" * 2001))
        self.assertIsNone(runtime.safe_approval_command("run password=hidden"))
        self.assertEqual(runtime.safe_approval_command("echo clean"), "echo clean")
        for endpoint in (
            None,
            "x" * 2049,
            "https:///api/agent/v1",
            "https://gateway.test/other",
            "http://[::1/api/agent/v1",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                runtime.validate_endpoint(endpoint)

    def test_binding_rejects_malformed_permissions_and_invalid_scopes(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "runtime-binding.json"
            binding = runtime.Binding(path)
            with self.assertRaises(ValueError):
                binding.save(None)
            base = {
                "endpoint": "https://gateway.test/api/agent/v1",
                "deviceId": "d",
                "token": "t",
                "accountScope": "scope",
            }
            with self.assertRaisesRegex(ValueError, "agent allowlist"):
                binding.save({**base, "allowedAgents": "echo"})
            with self.assertRaisesRegex(ValueError, "model allowlist"):
                binding.save({**base, "allowedModels": []})
            with self.assertRaisesRegex(ValueError, "model allowlist"):
                binding.save(
                    {
                        **base,
                        "allowedAgents": ["echo"],
                        "allowedModels": {"other": ["m"]},
                    }
                )
            with self.assertRaisesRegex(ValueError, "model allowlist"):
                binding.save(
                    {**base, "allowedAgents": ["echo"], "allowedModels": {"echo": [1]}}
                )
            with self.assertRaisesRegex(ValueError, "Invalid runtime binding"):
                binding.save({**base, "token": ""})
            path.write_text("[]")
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "Invalid runtime binding"):
                binding.load()
            path.write_text("{")
            with self.assertRaises(json.JSONDecodeError):
                binding.load()
            path.write_text("{}")
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "Unsafe runtime binding"):
                binding.load()
            path.chmod(0o600)
            path.write_text(
                '{"endpoint":"https://gateway.test/api/agent/v1","deviceId":"d","accountScope":"s"}'
            )
            with self.assertRaisesRegex(ValueError, "Invalid runtime binding"):
                binding.load()

    def test_binding_rejects_symlink_hardlink_wrong_owner_and_oversize(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.write_text("{}")
            target.chmod(0o600)
            link = root / "link"
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "Unsafe runtime binding"):
                runtime.Binding(link).load()
            hardlink = root / "hardlink"
            os.link(target, hardlink)
            with self.assertRaisesRegex(ValueError, "Unsafe runtime binding"):
                runtime.Binding(hardlink).load()
            target.unlink()
            oversized = root / "oversized"
            oversized.write_text(" " * 16_385)
            oversized.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "Unsafe runtime binding"):
                runtime.Binding(oversized).load()
            owner = root / "owner"
            owner.write_text("{}")
            owner.chmod(0o600)
            with (
                patch.object(runtime.os, "getuid", return_value=os.getuid() + 1),
                self.assertRaisesRegex(ValueError, "Unsafe runtime binding"),
            ):
                runtime.Binding(owner).load()

    def test_outbox_validation_migration_and_clear(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "runtime.sqlite3"
            old = sqlite3.connect(path)
            old.execute(
                "CREATE TABLE commands(id TEXT PRIMARY KEY,body TEXT,status TEXT,created REAL)"
            )
            old.commit()
            old.close()
            outbox = runtime.Outbox(path)
            self.assertIn(
                "result",
                {row[1] for row in outbox.db.execute("PRAGMA table_info(commands)")},
            )
            for call, value in (
                (outbox.add_event, None),
                (outbox.add_event, {"id": "bad"}),
                (outbox.add_receipt, None),
                (outbox.add_receipt, {"id": "bad"}),
            ):
                with (
                    self.subTest(call=call, value=value),
                    self.assertRaises(ValueError),
                ):
                    call(value)
            self.assertFalse(outbox.accept_command("bad", {"type": "start"}))
            self.assertFalse(outbox.accept_command(None, {"type": "start"}))
            self.assertIsNone(outbox.receipt("bad"))
            outbox.acknowledge(None)
            outbox.save_policy(
                {"agentId": "echo", "enabled": True, "allowedModels": []}
            )
            self.assertTrue(outbox.policies()["echo"]["enabled"])
            outbox.bind_device("d1", "a1")
            event_id = str(uuid.uuid4())
            outbox.add_event({"id": event_id, "type": "turn"})
            outbox.bind_device("d1", "a1")
            self.assertEqual(outbox.pending()[0][0]["id"], event_id)
            outbox.clear_device()
            self.assertEqual(outbox.pending(), ([], []))
            self.assertEqual(outbox.policy_version(), 0)
            outbox.close()

    def test_outbox_requires_uuid4_event_receipt_and_command_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            outbox = runtime.Outbox(Path(temporary) / "runtime.sqlite3")
            old_id = str(uuid.uuid1())
            with self.assertRaisesRegex(ValueError, "event ID"):
                outbox.add_event({"id": old_id, "type": "turn"})
            with self.assertRaisesRegex(ValueError, "receipt ID"):
                outbox.add_receipt({"id": old_id, "status": "accepted"})
            self.assertFalse(
                outbox.accept_command(old_id, {"id": old_id, "type": "start"})
            )
            canonical = str(uuid.uuid4())
            upper = canonical.upper()
            outbox.add_event({"id": upper, "type": "turn"})
            outbox.add_receipt({"id": upper, "status": "accepted"})
            self.assertTrue(
                outbox.accept_command(upper, {"id": upper, "type": "start"})
            )
            malformed = (
                uuid.uuid4().hex,
                "{" + str(uuid.uuid4()) + "}",
                "urn:uuid:" + str(uuid.uuid4()),
            )
            for bad_id in malformed:
                self.assertEqual(uuid.UUID(bad_id).version, 4)
                with self.assertRaisesRegex(ValueError, "event ID"):
                    outbox.add_event({"id": bad_id, "type": "turn"})
                with self.assertRaisesRegex(ValueError, "receipt ID"):
                    outbox.add_receipt({"id": bad_id, "status": "accepted"})
                self.assertFalse(
                    outbox.accept_command(bad_id, {"id": bad_id, "type": "start"})
                )
            outbox.close()

    def test_binding_is_private_and_separate_from_general_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtime-binding.json"
            binding = runtime.Binding(path)
            binding.save(
                {
                    "endpoint": "https://gateway.example/api/agent/v1",
                    "deviceId": "device-1",
                    "token": "secret",
                    "accountScope": "local-account",
                }
            )
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(binding.load()["deviceId"], "device-1")
            self.assertEqual(binding.load()["token"], "secret")
            binding.clear()
            self.assertIsNone(binding.load())

    def test_binding_cloud_only_agents_are_explicit_and_subset_of_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            binding = runtime.Binding(Path(tmp) / "runtime-binding.json")
            value = {
                "endpoint": "https://gateway.example/api/agent/v1",
                "deviceId": "device-1",
                "token": "secret",
                "accountScope": "550e8400-e29b-41d4-a716-446655440000",
                "allowedAgents": ["freehand", "claude"],
                "cloudOnlyAgents": ["claude"],
            }
            binding.save(value)
            self.assertEqual(binding.load()["cloudOnlyAgents"], ["claude"])
            with self.assertRaisesRegex(ValueError, "cloud-only"):
                binding.save({**value, "cloudOnlyAgents": ["not-allowed"]})

    def test_outbox_survives_restart_and_ack_is_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtime.sqlite3"
            queue = runtime.Outbox(path)
            event_id = "11111111-1111-4111-8111-111111111111"
            command_id = "22222222-2222-4222-8222-222222222222"
            queue.add_event({"id": event_id, "type": "turn", "status": "completed"})
            queue.add_receipt({"id": command_id, "status": "accepted"})
            queue.close()
            queue = runtime.Outbox(path)
            events, receipts = queue.pending()
            self.assertEqual([row["id"] for row in events], [event_id])
            self.assertEqual([row["id"] for row in receipts], [command_id])
            queue.acknowledge([event_id, command_id])
            self.assertEqual(queue.pending()[0], [])
            self.assertEqual(queue.pending()[1], [])

    def test_duplicate_command_ids_are_not_reexecuted(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = runtime.Outbox(Path(tmp) / "runtime.sqlite3")
            ident = "22222222-2222-4222-8222-222222222222"
            self.assertTrue(
                queue.accept_command(
                    ident, {"id": ident, "type": "start", "prompt": "must not persist"}
                )
            )
            self.assertNotIn(
                "must not persist",
                queue.db.execute(
                    "SELECT body FROM commands WHERE id=?", (ident,)
                ).fetchone()[0],
            )
            result = {"id": ident, "status": "accepted"}
            queue.add_receipt(result)
            queue.command_status(ident, "finished", result)
            self.assertFalse(
                queue.accept_command(ident, {"id": ident, "type": "start"})
            )
            self.assertEqual(queue.receipt(ident)["status"], "accepted")
            queue.acknowledge([ident])
            self.assertEqual(queue.receipt(ident)["status"], "accepted")
            self.assertFalse(
                queue.accept_command(ident, {"id": ident, "type": "start"})
            )

    def test_rebinding_to_another_local_scope_clears_device_outbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = runtime.Outbox(Path(tmp) / "runtime.sqlite3")
            event_id = "11111111-1111-4111-8111-111111111111"
            queue.bind_device("device-1", "account-a")
            queue.add_event({"id": event_id, "type": "turn", "status": "completed"})
            queue.bind_device("device-1", "account-b")
            self.assertEqual(queue.pending(), ([], []))

    def test_cloud_policy_only_reduces_local_agent_and_model_allowlist(self):
        binding = {
            "allowedAgents": ["echo-a"],
            "allowedModels": {"echo-a": ["m1", "m2"]},
        }
        result = runtime.apply_policy(
            binding,
            "echo-a",
            {"agentId": "echo-a", "enabled": True, "allowedModels": ["m2", "m3"]},
            ["m1", "m2", "m3"],
        )
        self.assertEqual(
            result, {"agentId": "echo-a", "enabled": True, "allowedModels": ["m2"]}
        )
        self.assertFalse(
            runtime.apply_policy(
                binding,
                "echo-b",
                {"agentId": "echo-b", "enabled": True, "allowedModels": ["m1"]},
                ["m1"],
            )["enabled"]
        )
        self.assertEqual(
            runtime.apply_policy(
                binding,
                "echo-a",
                {"agentId": "echo-a", "enabled": True, "allowedModels": "bad"},
                ["m1", "m2"],
            )["allowedModels"],
            ["m1", "m2"],
        )

    def test_visible_content_is_opt_in_and_secret_patterns_are_redacted(self):
        event = runtime.turn_event("echo-a", "thread", "turn", "completed")
        self.assertNotIn("userText", event)
        self.assertNotIn("assistantText", event)
        approval = runtime.approval_event(
            "echo-a",
            "thread",
            "turn",
            "agw-11111111-1111-4111-8111-111111111111",
            "echo ok",
            "2099-01-01T00:00:00Z",
        )
        self.assertNotIn("taskId", approval)
        self.assertEqual(
            runtime.safe_text("Authorization: Bearer abcdefghijklmnop"),
            "Authorization: [redacted]",
        )

    def test_safe_text_redacts_agw_device_token_before_truncating(self):
        token = "agwd_" + "synthetic" * 4
        text = "x" * 3987 + " " + token

        self.assertEqual(runtime.safe_text(text), "x" * 3987 + " [redacted]")

    def test_empty_intersection_stays_denied_after_policy_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = SimpleNamespace(
                catalog={"m1": object(), "m2": object()}, kind="echo", command=""
            )
            host = SimpleNamespace(active={})
            svc = SimpleNamespace(
                cfg=SimpleNamespace(profiles={"echo-a": profile}, approval=30),
                hosts={"echo-a": host},
            )
            agent = runtime.Runtime(svc, Path(tmp))
            try:
                binding = {
                    "allowedAgents": ["echo-a"],
                    "allowedModels": {"echo-a": ["m1"]},
                }
                agent.apply_response(
                    {
                        "policyVersion": 1,
                        "policies": [
                            {
                                "agentId": "echo-a",
                                "enabled": True,
                                "allowedModels": ["m2"],
                            }
                        ],
                        "commands": [],
                    },
                    binding,
                )
                self.assertEqual(
                    agent.effective_policy("echo-a", binding)["allowedModels"], []
                )
            finally:
                agent.outbox.close()


class RuntimeCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensitive_or_truncated_approval_is_not_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = SimpleNamespace(
                cfg=SimpleNamespace(profiles={}, approval=30), hosts={}
            )
            agent = runtime.Runtime(svc, Path(tmp))
            self.addAsyncCleanup(agent.close)
            agent.binding.save(
                {
                    "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                    "deviceId": "device-synthetic",
                    "token": "synthetic-token",
                    "accountScope": "local-scope",
                    "allowedAgents": [],
                    "enabled": True,
                }
            )
            connection = SimpleNamespace(agent_id="echo-a", task_id="task-1")
            base = {"threadId": "thread-1", "turnId": "turn-1"}
            agent.approval_notice(
                connection,
                "agw-11111111-1111-4111-8111-111111111111",
                {**base, "command": "write file with password=synthetic-secret"},
            )
            agent.approval_notice(
                connection,
                "agw-22222222-2222-4222-8222-222222222222",
                {**base, "command": "x" * 2001},
            )
            self.assertEqual(agent.approvals, {})
            self.assertEqual(agent.outbox.pending()[0], [])

    async def test_locally_resolved_approval_rejects_late_cloud_decision(self):
        class ApprovalBackend(Backend):
            capabilities = frozenset({"approve"})

            async def run(self, prompt, emit, approve):
                allowed = await approve({"command": "write synthetic.txt"})
                await emit(
                    {"type": "text", "delta": "allowed" if allowed else "denied"}
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = root / "project"
            project.mkdir()
            profile = Profile(
                "echo-a", "echo", "Synthetic Echo", "", project, ("echo/default",), {}
            )
            cfg = SimpleNamespace(
                profiles={"echo-a": profile},
                approval=30,
                limit=2,
                global_limit=2,
                idle=60,
                worker_silence=30,
            )
            with patch.object(engine, "HOME", root / "state"):
                host = Host(
                    cfg,
                    profile,
                    "local-test-account",
                    {"status": "connected"},
                    ApprovalBackend,
                )
                agent = runtime.Runtime(
                    SimpleNamespace(cfg=cfg, hosts={"echo-a": host}), root / "runtime"
                )
                self.addAsyncCleanup(host.close)
                self.addAsyncCleanup(agent.close)
                binding = {"allowedAgents": ["echo-a"], "allowedModels": {}}
                agent.binding.save(
                    {
                        "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                        "deviceId": "device-synthetic",
                        "token": "synthetic-token",
                        "accountScope": "local-scope",
                        **binding,
                        "enabled": True,
                    }
                )
                agent.policies["echo-a"] = {
                    "agentId": "echo-a",
                    "enabled": True,
                    "allowedModels": [],
                }
                start_id = "33333333-3333-4333-8333-333333333333"
                await agent.command(
                    {
                        "id": start_id,
                        "type": "start",
                        "agentId": "echo-a",
                        "taskId": "task-late",
                        "prompt": "ask",
                        "expiresAt": "2099-01-01T00:00:00Z",
                    },
                    binding,
                )
                async with asyncio.timeout(3):
                    while not agent.approvals:
                        await asyncio.sleep(0.01)
                approval_id, entry = next(iter(agent.approvals.items()))
                host.approval_response(
                    entry[0], {"id": approval_id, "result": {"decision": "decline"}}
                )
                agent.approval_resolved(entry[0], approval_id)
                late_id = "44444444-4444-4444-8444-444444444444"
                await agent.command(
                    {
                        "id": late_id,
                        "type": "approve",
                        "agentId": "echo-a",
                        "taskId": "task-late",
                        "threadId": entry[1],
                        "turnId": entry[2],
                        "approvalId": approval_id,
                        "decision": "accept",
                        "expiresAt": entry[5],
                    },
                    binding,
                )
                self.assertEqual(agent.outbox.receipt(late_id)["status"], "rejected")
                async with asyncio.timeout(3):
                    while host.active:
                        await asyncio.sleep(0.01)
                thread_id = next(iter(agent.connections))[1]
                history = host.store.turns(thread_id)
                self.assertNotIn("allowed", str(history))

    async def test_unbound_runtime_is_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = SimpleNamespace(
                cfg=SimpleNamespace(profiles={}, approval=30), hosts={}
            )
            agent = runtime.Runtime(svc, Path(tmp))
            self.addAsyncCleanup(agent.close)
            self.assertEqual(agent.status()["connected"], False)
            self.assertEqual(agent.status()["bound"], False)

    async def test_local_event_wakes_idle_long_poll_and_enters_next_batch(self):
        calls = []
        first_started = asyncio.Event()
        second_started = asyncio.Event()

        class SyncClient:
            def __init__(self, _binding):
                pass

            async def post_async(self, body):
                calls.append(body)
                if len(calls) == 1:
                    first_started.set()
                    await asyncio.Event().wait()
                second_started.set()
                return {"ack": [], "policyVersion": 0, "commands": [], "policies": []}

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(runtime, "SyncClient", SyncClient),
        ):
            svc = SimpleNamespace(
                cfg=SimpleNamespace(profiles={}, approval=30), hosts={}
            )
            agent = runtime.Runtime(svc, Path(tmp))
            self.addAsyncCleanup(agent.close)
            agent.binding.save(
                {
                    "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                    "deviceId": "device-synthetic",
                    "token": "synthetic-token",
                    "accountScope": "local-scope",
                    "allowedAgents": [],
                    "enabled": True,
                }
            )
            agent.start_task()
            await asyncio.wait_for(first_started.wait(), 1)
            event = {
                "id": "99999999-9999-4999-8999-999999999999",
                "type": "turn",
                "agentId": "echo-a",
                "threadId": "t",
                "turnId": "u",
                "status": "completed",
                "at": "2026-12-26T00:00:00.000Z",
            }
            agent.outbox.add_event(event)
            agent.wake()
            await asyncio.wait_for(second_started.wait(), 1)
            self.assertEqual(calls[1]["events"], [event])

    async def test_sync_uses_loopback_post_and_refuses_redirects(self):
        seen = []
        redirect = [False]

        async def handle(reader, writer):
            header = await reader.readuntil(b"\r\n\r\n")
            lines = header.decode().split("\r\n")
            method, path, _version = lines[0].split(" ", 2)
            headers = {
                key.lower(): value.strip()
                for key, _, value in (
                    line.partition(":") for line in lines[1:] if ":" in line
                )
            }
            body = await reader.readexactly(int(headers.get("content-length", "0")))
            seen.append((method, path, headers, body))
            if path == "/api/agent/v1/runtime/sync" and redirect[0]:
                writer.write(
                    b"HTTP/1.1 302 Found\r\nLocation: /moved\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            elif path == "/api/agent/v1/runtime/sync":
                data = b'{"ack":[],"commands":[],"policies":[]}'
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: "
                    + str(len(data)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + data
                )
            else:
                writer.write(
                    b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        binding = {
            "endpoint": f"http://127.0.0.1:{port}/api/agent/v1",
            "token": "private-device-token",
        }
        try:
            result = await runtime.SyncClient(binding, timeout=2).post_async(
                {"version": 1, "agents": [], "events": [], "receipts": []}
            )
            self.assertEqual(result["commands"], [])
            method, path, headers, body = seen[-1]
            self.assertEqual(
                (method, path), ("POST", "/api/agent/v1/runtime/sync")
            )
            self.assertEqual(headers["authorization"], "Bearer private-device-token")
            self.assertNotIn("accountKey", body.decode())
            redirect[0] = True
            with self.assertRaisesRegex(RuntimeError, "redirect rejected"):
                await runtime.SyncClient(binding, timeout=2).post_async(
                    {"version": 1, "agents": [], "events": [], "receipts": []}
                )
            self.assertEqual(len(seen), 2)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_uses_existing_host_thread_turn_protocol_and_is_idempotent(
        self,
    ):
        class Host:
            account = "local-account-secret"

            def __init__(self):
                self.calls = []
                self.active = {}

            def disconnect(self, _connection):
                pass

            async def request(self, connection, method, params):
                self.calls.append((connection, method, params))
                if method == "thread/start":
                    return {"thread": {"id": "thread-local"}}
                if method == "turn/start":
                    return {"turn": {"id": "turn-local"}}
                raise AssertionError(method)

        with tempfile.TemporaryDirectory() as tmp:
            profile = SimpleNamespace(
                key="echo-a",
                kind="echo",
                label="Echo",
                command="",
                catalog={"m1": object()},
                default="m1",
            )
            host = Host()
            svc = SimpleNamespace(
                cfg=SimpleNamespace(profiles={"echo-a": profile}, approval=30),
                hosts={"echo-a": host},
            )
            agent = runtime.Runtime(svc, Path(tmp))
            self.addAsyncCleanup(agent.close)
            binding = {
                "allowedAgents": ["echo-a"],
                "allowedModels": {},
                "shareContent": False,
            }
            agent.policies["echo-a"] = {
                "agentId": "echo-a",
                "enabled": True,
                "allowedModels": ["m1"],
            }
            ident = "22222222-2222-4222-8222-222222222222"
            command = {
                "id": ident,
                "type": "start",
                "taskId": "task-1",
                "agentId": "echo-a",
                "prompt": "private synthetic prompt",
                "model": "m1",
                "expiresAt": "2099-01-01T00:00:00Z",
            }
            await agent.command(command, binding)
            self.assertEqual(
                [call[1] for call in host.calls], ["thread/start", "turn/start"]
            )
            self.assertEqual(host.calls[1][2]["clientUserMessageId"], ident)
            self.assertEqual(
                agent.outbox.receipt(ident),
                {
                    "id": ident,
                    "status": "accepted",
                    "threadId": "thread-local",
                    "turnId": "turn-local",
                },
            )
            await agent.command(command, binding)
            self.assertEqual(len(host.calls), 2)
            self.assertFalse(agent.outbox.remote_thread("echo-b", "thread-local"))
            disabled = agent.apply_response(
                {
                    "policyVersion": 2,
                    "policies": [
                        {"agentId": "echo-a", "enabled": False, "allowedModels": []}
                    ],
                    "commands": [
                        {"id": "33333333-3333-4333-8333-333333333333", "type": "start"}
                    ],
                },
                binding,
            )
            await agent.command(
                {**disabled[0], "expiresAt": "2099-01-01T00:00:00Z"}, binding
            )
            self.assertEqual(len(host.calls), 2)
            self.assertFalse(agent.effective_policy("echo-a", binding)["enabled"])
            self.assertEqual(
                agent.apply_response(
                    {
                        "policyVersion": 1,
                        "policies": [],
                        "commands": [{"id": "44444444-4444-4444-8444-444444444444"}],
                    },
                    binding,
                ),
                [],
            )
            state_dir = Path(tmp)
            resumed = runtime.Runtime(svc, state_dir)
            self.addAsyncCleanup(resumed.close)
            self.assertEqual(resumed.outbox.policy_version(), 2)
            self.assertFalse(resumed.effective_policy("echo-a", binding)["enabled"])
            payload = {
                "events": agent.outbox.pending()[0],
                "receipts": agent.outbox.pending()[1],
            }
            self.assertNotIn("local-account-secret", str(payload))
            self.assertNotIn("private synthetic prompt", str(payload))

    async def test_synthetic_echo_command_runs_through_real_host_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = root / "state"
            project = root / "project"
            project.mkdir()
            profile = Profile(
                "echo-a", "echo", "Synthetic Echo", "", project, ("echo/default",), {}
            )
            cfg = SimpleNamespace(
                profiles={"echo-a": profile},
                approval=30,
                limit=2,
                global_limit=2,
                idle=60,
                worker_silence=30,
            )
            with patch.object(engine, "HOME", state):
                host = Host(cfg, profile, "local-test-account", {"status": "connected"})
                svc = SimpleNamespace(cfg=cfg, hosts={"echo-a": host})
                agent = runtime.Runtime(svc, state / "runtime")
                self.addAsyncCleanup(host.close)
                self.addAsyncCleanup(agent.close)
                binding = {
                    "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                    "deviceId": "device-synthetic",
                    "token": "synthetic-token",
                    "accountScope": "local-scope",
                    "allowedAgents": ["echo-a"],
                    "allowedModels": {},
                    "shareContent": False,
                    "enabled": True,
                }
                agent.binding.save(binding)
                agent.policies["echo-a"] = {
                    "agentId": "echo-a",
                    "enabled": True,
                    "allowedModels": [],
                }
                ident = "55555555-5555-4555-8555-555555555555"
                await agent.command(
                    {
                        "id": ident,
                        "type": "start",
                        "agentId": "echo-a",
                        "taskId": "task-echo",
                        "prompt": "synthetic remote request",
                        "expiresAt": "2099-01-01T00:00:00Z",
                    },
                    binding,
                )
                receipt = agent.outbox.receipt(ident)
                self.assertEqual(receipt["status"], "accepted", receipt)
                async with asyncio.timeout(3):
                    while host.active:
                        await asyncio.sleep(0.01)
                events, _ = agent.outbox.pending()
                self.assertEqual(
                    [event["status"] for event in events if event["type"] == "turn"],
                    ["inProgress", "completed"],
                )
                self.assertTrue(
                    all(
                        "userText" not in event and "assistantText" not in event
                        for event in events
                    )
                )

    async def test_remote_approval_is_exact_expiring_and_fails_closed(self):
        class ApprovalBackend(Backend):
            capabilities = frozenset({"approve"})

            async def run(self, prompt, emit, approve):
                allowed = await approve(
                    {"command": "write synthetic.txt", "reason": "synthetic approval"}
                )
                await emit(
                    {"type": "text", "delta": "allowed" if allowed else "denied"}
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = root / "project"
            project.mkdir()
            profile = Profile(
                "echo-a", "echo", "Synthetic Echo", "", project, ("echo/default",), {}
            )
            cfg = SimpleNamespace(
                profiles={"echo-a": profile},
                approval=30,
                limit=2,
                global_limit=2,
                idle=60,
                worker_silence=30,
            )
            with patch.object(engine, "HOME", root / "state"):
                host = Host(
                    cfg,
                    profile,
                    "local-test-account",
                    {"status": "connected"},
                    ApprovalBackend,
                )
                svc = SimpleNamespace(cfg=cfg, hosts={"echo-a": host})
                agent = runtime.Runtime(svc, root / "runtime")
                self.addAsyncCleanup(host.close)
                self.addAsyncCleanup(agent.close)
                binding = {"allowedAgents": ["echo-a"], "allowedModels": {}}
                agent.binding.save(
                    {
                        "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                        "deviceId": "device-synthetic",
                        "token": "synthetic-token",
                        "accountScope": "local-scope",
                        "allowedAgents": ["echo-a"],
                        "allowedModels": {},
                        "enabled": True,
                    }
                )
                agent.policies["echo-a"] = {
                    "agentId": "echo-a",
                    "enabled": True,
                    "allowedModels": [],
                }
                start_id = "66666666-6666-4666-8666-666666666666"
                await agent.command(
                    {
                        "id": start_id,
                        "type": "start",
                        "agentId": "echo-a",
                        "taskId": "task-approval",
                        "prompt": "ask",
                        "expiresAt": "2099-01-01T00:00:00Z",
                    },
                    binding,
                )
                async with asyncio.timeout(3):
                    while not any(
                        event.get("type") == "approval"
                        and event.get("status") == "pending"
                        for event in agent.outbox.pending()[0]
                    ):
                        await asyncio.sleep(0.01)
                pending = next(
                    event
                    for event in agent.outbox.pending()[0]
                    if event.get("type") == "approval"
                    and event.get("status") == "pending"
                )
                original_pending = host.approvals[pending["approvalId"]]
                unavailable_id = "99999999-9999-4999-8999-999999999999"
                host.approvals.pop(pending["approvalId"])
                await agent.command(
                    {
                        "id": unavailable_id,
                        "type": "approve",
                        "agentId": "echo-a",
                        "taskId": "task-approval",
                        "threadId": pending["threadId"],
                        "turnId": pending["turnId"],
                        "approvalId": pending["approvalId"],
                        "decision": "accept",
                        "expiresAt": pending["expiresAt"],
                    },
                    binding,
                )
                self.assertEqual(
                    agent.outbox.receipt(unavailable_id)["status"], "rejected"
                )
                host.approvals[pending["approvalId"]] = original_pending
                mismatch_id = "77777777-7777-4777-8777-777777777777"
                await agent.command(
                    {
                        "id": mismatch_id,
                        "type": "approve",
                        "agentId": "echo-a",
                        "taskId": "task-approval",
                        "threadId": "other-thread",
                        "turnId": pending["turnId"],
                        "approvalId": pending["approvalId"],
                        "decision": "accept",
                        "expiresAt": pending["expiresAt"],
                    },
                    binding,
                )
                self.assertEqual(
                    agent.outbox.receipt(mismatch_id)["status"], "rejected"
                )
                approve_id = "88888888-8888-4888-8888-888888888888"
                await agent.command(
                    {
                        "id": approve_id,
                        "type": "approve",
                        "agentId": "echo-a",
                        "taskId": "task-approval",
                        "threadId": pending["threadId"],
                        "turnId": pending["turnId"],
                        "approvalId": pending["approvalId"],
                        "decision": "accept",
                        "expiresAt": pending["expiresAt"],
                    },
                    binding,
                )
                self.assertEqual(agent.outbox.receipt(approve_id)["status"], "accepted")
                async with asyncio.timeout(3):
                    while host.active:
                        await asyncio.sleep(0.01)
                self.assertTrue(
                    any(
                        event.get("type") == "approval"
                        and event.get("status") == "accepted"
                        for event in agent.outbox.pending()[0]
                    )
                )


class SyncClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = {
            "endpoint": "http://127.0.0.1:8123/api/agent/v1",
            "token": "synthetic-token",
        }
        self.url = self.binding["endpoint"] + "/runtime/sync"

    def test_sync_client_post_handles_status_body_and_transport_errors(self):
        class Response:
            def __init__(
                self,
                body=b'{"ack":[],"commands":[],"policies":[]}',
                status=200,
                url=None,
            ):
                self.body = body
                self.status = status
                self.url = url or "http://127.0.0.1:8123/api/agent/v1/runtime/sync"

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def geturl(self):
                return self.url

            def read(self, size=-1):
                return self.body[:size]

        client = runtime.SyncClient(self.binding)
        self.assertIsNone(
            runtime._NoRedirect().redirect_request(
                None, None, 302, "redirect", {}, "https://other.test"
            )
        )
        with patch.object(
            client.opener, "open", return_value=Response()
        ) as open_request:
            self.assertEqual(client.post({"version": 1})["ack"], [])
            self.assertEqual(
                open_request.call_args.kwargs["timeout"], runtime.SYNC_TIMEOUT
            )
        oversized_request = {"text": "x" * runtime.MAX_BODY}
        with self.assertRaisesRegex(RuntimeError, "request too large"):
            client.post(oversized_request)
        for response in (
            Response(status=201),
            Response(url=self.url + "/other"),
            Response(body=b"x" * (runtime.MAX_BODY + 1)),
            Response(body=b"not-json"),
            Response(body=b"[]"),
        ):
            with (
                patch.object(client.opener, "open", return_value=response),
                self.assertRaises(RuntimeError),
            ):
                client.post({"version": 1})
        for error, expected in (
            (
                HTTPError(self.url, 401, "Unauthorized", {}, None),
                runtime.RuntimeUnauthorized,
            ),
            (
                HTTPError(self.url, 403, "Forbidden", {}, None),
                runtime.RuntimeUnauthorized,
            ),
            (HTTPError(self.url, 302, "Redirect", {}, None), RuntimeError),
            (HTTPError(self.url, 500, "Failure", {}, None), RuntimeError),
            (URLError("offline"), RuntimeError),
            (OSError("offline"), RuntimeError),
        ):
            with (
                patch.object(client.opener, "open", side_effect=error),
                self.assertRaises(expected),
            ):
                client.post({"version": 1})

    async def test_async_sync_client_status_redirect_body_and_errors(self):
        class Content:
            def __init__(self, body):
                self.body = body

            async def iter_chunked(self, size):
                for offset in range(0, len(self.body), size):
                    yield self.body[offset : offset + size]

        class Response:
            def __init__(
                self,
                status=200,
                body=b'{"ack":[],"commands":[],"policies":[]}',
                url=None,
            ):
                self.status = status
                self.url = url or "http://127.0.0.1:8123/api/agent/v1/runtime/sync"
                self.content = Content(body)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

        class Session:
            def __init__(self, response=None, error=None):
                self.response = response
                self.error = error

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            def post(self, *_args, **_kwargs):
                if self.error:
                    raise self.error
                return self.response

        client = runtime.SyncClient(self.binding)
        with patch.object(
            runtime.aiohttp, "ClientSession", return_value=Session(Response())
        ):
            self.assertEqual((await client.post_async({"version": 1}))["commands"], [])
        oversized_request = {"text": "x" * runtime.MAX_BODY}
        with self.assertRaisesRegex(RuntimeError, "request too large"):
            await client.post_async(oversized_request)
        cases = (
            (Response(status=401), runtime.RuntimeUnauthorized),
            (Response(status=403), runtime.RuntimeUnauthorized),
            (Response(status=302), RuntimeError),
            (Response(status=500), RuntimeError),
            (Response(url=self.url + "/redirect"), RuntimeError),
            (Response(body=b"x" * (runtime.MAX_BODY + 1)), RuntimeError),
            (Response(body=b"bad-json"), RuntimeError),
            (Response(body=b"[]"), RuntimeError),
        )
        for response, expected in cases:
            with (
                patch.object(
                    runtime.aiohttp, "ClientSession", return_value=Session(response)
                ),
                self.assertRaises(expected),
            ):
                await client.post_async({"version": 1})
        for error in (
            TimeoutError(),
            runtime.aiohttp.ClientConnectionError("offline"),
            OSError("offline"),
        ):
            with (
                patch.object(
                    runtime.aiohttp, "ClientSession", return_value=Session(error=error)
                ),
                self.assertRaisesRegex(RuntimeError, "unavailable"),
            ):
                await client.post_async({"version": 1})


class RuntimeBranchTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self, temporary, profiles=None, hosts=None):
        service = SimpleNamespace(
            cfg=SimpleNamespace(profiles=profiles or {}, approval=30),
            hosts=hosts or {},
        )
        return runtime.Runtime(service, Path(temporary))

    @staticmethod
    def binding(enabled=True):
        return {
            "endpoint": "http://127.0.0.1:8123/api/agent/v1",
            "deviceId": "device-synthetic",
            "token": "synthetic-token",
            "accountScope": "local-scope",
            "allowedAgents": ["echo-a"],
            "allowedModels": {},
            "enabled": enabled,
            "shareContent": False,
        }

    async def test_runtime_status_reports_live_host_account_anchor_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            account = "a" * 20
            host = SimpleNamespace(
                account=account, status={"status": "connected"}
            )
            service = SimpleNamespace(
                cfg=SimpleNamespace(profiles={}, enabled={"freehand"}),
                hosts={"freehand": host},
            )
            instance = runtime.Runtime(service, Path(temporary))
            binding = {
                "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                "deviceId": "device-synthetic",
                "token": "synthetic-token",
                "accountScope": "local-scope",
                "allowedAgents": ["freehand"],
                "cloudOnlyAgents": [],
                "allowedModels": {},
                "hostAccountAgentId": "freehand",
                "hostAccountScope": account,
                "enabled": True,
                "shareContent": True,
            }
            instance.binding.save(binding)
            self.assertTrue(instance.status()["hostAccountValidated"])
            host.account = "b" * 20
            self.assertFalse(instance.status()["hostAccountValidated"])
            instance.outbox.close()

    async def test_cloud_only_host_uses_bound_local_account_without_remote_registration(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = root / "project"
            project.mkdir()
            donor_profile = Profile(
                "freehand", "echo", "Normal Host", "", project, ("m1",), {}
            )
            executable = root / "claude-agent"
            executable.write_text("synthetic")
            executable.chmod(0o700)
            cloud_profile = Profile(
                "claude", "claude", "Cloud Only Host", str(executable), project, ("m1",), {}
            )
            cfg = SimpleNamespace(
                profiles={"freehand": donor_profile, "claude": cloud_profile},
                enabled={"freehand"},
                approval=30,
                limit=2,
                global_limit=2,
                idle=60,
                worker_silence=30,
            )
            with patch.object(engine, "HOME", root / "state"):
                donor = Host(
                    cfg, donor_profile, "a" * 20, {"status": "connected"}
                )
                service = SimpleNamespace(cfg=cfg, hosts={"freehand": donor})
                agent = runtime.Runtime(service, root / "runtime")
                self.addAsyncCleanup(donor.close)
                self.addAsyncCleanup(agent.close)
                created = []

                class CloudHost:
                    def __init__(self, _cfg, profile, account, status, active_count=None):
                        self.profile = profile
                        self.account = account
                        self.status = status
                        self.active = {}
                        self.on_turn_finished = None
                        self.on_timing = None
                        self.on_request_id = None
                        self.discovery = SimpleNamespace(start=lambda: None)
                        self.closed = False
                        created.append(self)

                    async def close(self):
                        self.closed = True

                binding = {
                    "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                    "deviceId": "device-synthetic",
                    "token": "synthetic-token",
                    "accountScope": "550e8400-e29b-41d4-a716-446655440000",
                    "hostAccountScope": "a" * 20,
                    "hostAccountAgentId": "freehand",
                    "allowedAgents": ["freehand", "claude"],
                    "cloudOnlyAgents": ["claude"],
                    "allowedModels": {},
                    "enabled": True,
                }
                agent.binding.save(binding)
                with patch("agw.engine.Host", CloudHost):
                    await agent.ensure_cloud_only_hosts(binding)
                cloud_host = agent.cloud_only_hosts["claude"]
                self.assertEqual(cloud_host.account, "a" * 20)
                self.assertEqual(len(created), 1)
                self.assertNotIn("claude", service.hosts)
                self.assertIs(agent.host_for("claude"), cloud_host)
                self.assertIs(agent.host_for("freehand"), donor)

    async def test_cloud_only_host_rejects_changed_local_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = root / "project"
            project.mkdir()
            normal = Profile("freehand", "echo", "Normal", "", project, ("m1",), {})
            cloud = Profile("claude", "echo", "Cloud", "", project, ("m1",), {})
            cfg = SimpleNamespace(
                profiles={"freehand": normal, "claude": cloud}, enabled={"freehand"}
            )
            donor = SimpleNamespace(account="b" * 20, status={"status": "connected"})
            service = SimpleNamespace(cfg=cfg, hosts={"freehand": donor})
            agent = runtime.Runtime(service, root / "runtime")
            self.addAsyncCleanup(agent.close)
            binding = {
                "accountScope": "550e8400-e29b-41d4-a716-446655440000",
                "hostAccountScope": "a" * 20,
                "allowedAgents": ["freehand", "claude"],
                "cloudOnlyAgents": ["claude"],
            }
            await agent.ensure_cloud_only_hosts(binding)
            self.assertEqual(agent.cloud_only_hosts, {})
            self.assertEqual(agent.cloud_only_errors["claude"], "account_mismatch")

    async def test_cloud_only_account_anchor_prefers_original_freehand_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            project = root / "project"
            project.mkdir()
            executable = root / "claude-agent"
            executable.write_text("synthetic")
            executable.chmod(0o700)
            profiles = {
                key: Profile(key, kind, key, command, project, ("m1",), {})
                for key, kind, command in (
                    ("freehand", "echo", ""),
                    ("antigravity", "echo", ""),
                    ("claude", "claude", str(executable)),
                )
            }
            cfg = SimpleNamespace(
                profiles=profiles, enabled={"freehand", "antigravity"}
            )

            class Donor:
                def __init__(self, account):
                    self.account = account
                    self.status = {"status": "connected"}
                    self.active = {}

            service = SimpleNamespace(
                cfg=cfg,
                hosts={"freehand": Donor("a" * 20), "antigravity": Donor("b" * 20)},
            )
            agent = runtime.Runtime(service, root / "runtime")
            self.addAsyncCleanup(agent.close)
            binding = {
                "endpoint": "http://127.0.0.1:8123/api/agent/v1",
                "deviceId": "device-synthetic",
                "token": "synthetic-token",
                "accountScope": "550e8400-e29b-41d4-a716-446655440000",
                "allowedAgents": ["antigravity", "freehand", "claude"],
                "cloudOnlyAgents": ["claude"],
                "allowedModels": {},
                "enabled": True,
            }
            agent.binding.save(binding)

            class CloudHost:
                def __init__(self, _cfg, profile, account, status, active_count=None):
                    self.profile = profile
                    self.account = account
                    self.status = status
                    self.active = {}
                    self.discovery = SimpleNamespace(start=lambda: None)

                async def close(self):
                    pass

            with patch("agw.engine.Host", CloudHost):
                await agent.ensure_cloud_only_hosts(binding)
            self.assertEqual(agent.cloud_only_hosts["claude"].account, "a" * 20)
            saved = agent.binding.load()
            self.assertEqual(saved["hostAccountAgentId"], "freehand")
            self.assertEqual(saved["hostAccountScope"], "a" * 20)

    async def test_cloud_command_can_use_private_cloud_only_host(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = SimpleNamespace(
                key="claude",
                kind="echo",
                command="",
                catalog={"m1": object()},
                default="m1",
            )

            class Host:
                def __init__(self):
                    self.active = {}
                    self.calls = []

                def disconnect(self, _connection):
                    pass

                async def close(self):
                    pass

                async def request(self, connection, method, params):
                    self.calls.append(method)
                    if method == "thread/start":
                        return {"thread": {"id": "thread-cloud-only"}}
                    if method == "turn/start":
                        return {"turn": {"id": "turn-cloud-only"}}
                    raise AssertionError(method)

            host = Host()
            service = SimpleNamespace(
                cfg=SimpleNamespace(profiles={"claude": profile}, enabled=set()),
                hosts={},
            )
            agent = runtime.Runtime(service, Path(temporary))
            self.addAsyncCleanup(agent.close)
            agent.cloud_only_hosts["claude"] = host
            binding = {
                "allowedAgents": ["claude"],
                "cloudOnlyAgents": ["claude"],
                "allowedModels": {"claude": ["m1"]},
            }
            agent.policies["claude"] = {
                "agentId": "claude",
                "enabled": True,
                "allowedModels": ["m1"],
            }
            command_id = str(uuid.uuid4())
            await agent.command(
                {
                    "id": command_id,
                    "type": "start",
                    "agentId": "claude",
                    "taskId": "task-cloud-only",
                    "prompt": "synthetic request",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(command_id)["status"], "accepted")
            self.assertEqual(host.calls, ["thread/start", "turn/start"])
            self.assertEqual(service.hosts, {})

    async def test_local_bind_accepts_only_explicit_available_cloud_only_profiles(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary).resolve()
            executable = project / "claude-agent"
            executable.write_text("synthetic")
            executable.chmod(0o700)
            normal = Profile("freehand", "echo", "Normal", "", project, ("m1",), {})
            hidden = Profile("claude", "claude", "Cloud", str(executable), project, ("m1",), {})
            cfg = SimpleNamespace(
                profiles={"freehand": normal, "claude": hidden}, enabled={"freehand"}
            )

            class Runtime:
                async def configure(self, action, value):
                    return {"action": action, "agents": value["allowedAgents"]}

            service = Service.__new__(Service)
            service.cfg = cfg
            service.runtime = Runtime()
            value = {
                "endpoint": "https://gateway.example/api/agent/v1",
                "deviceId": "device-synthetic",
                "token": "synthetic-token",
                "accountScope": "550e8400-e29b-41d4-a716-446655440000",
                "allowedAgents": ["freehand", "claude"],
                "cloudOnlyAgents": ["claude"],
            }
            result = await service.control({"op": "runtime-bind", "binding": value})
            self.assertEqual(result["agents"], ["freehand", "claude"])
            for invalid in (
                {**value, "cloudOnlyAgents": ["unknown"]},
                {**value, "cloudOnlyAgents": ["freehand"]},
                {**value, "allowedAgents": ["freehand", "claude"], "cloudOnlyAgents": []},
            ):
                with self.assertRaises(ValueError):
                    await service.control({"op": "runtime-bind", "binding": invalid})

    def test_service_concurrency_counts_cloud_only_host_turns(self):
        service = Service.__new__(Service)
        service.hosts = {"freehand": SimpleNamespace(active={"one": object()})}
        service._draining = set()
        service.runtime = SimpleNamespace(
            cloud_only_hosts={"claude": SimpleNamespace(active={"two": object()})}
        )
        self.assertEqual(service.active_count(), 2)

    async def test_configure_status_connect_disconnect_unbind_and_invalid_states(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            self.assertEqual((await agent.configure("status"))["bound"], False)
            with self.assertRaisesRegex(ValueError, "not bound"):
                await agent.configure("connect")
            with self.assertRaisesRegex(ValueError, "Unknown runtime action"):
                await agent.configure("not-an-action")
            await agent.configure("disconnect")
            self.assertFalse(agent.status()["connected"])
            await agent.configure("bind", self.binding(False))
            with self.assertRaisesRegex(ValueError, "already bound"):
                await agent.configure("bind", self.binding())
            await agent.configure("connect")
            self.assertTrue(agent.status()["connected"])
            task = agent.task
            agent.start_task()
            self.assertIs(agent.task, task)
            await agent.configure("disconnect")
            self.assertFalse(agent.status()["connected"])
            await agent.configure("connect")
            self.assertTrue(agent.status()["connected"])
            agent.outbox.add_event({"id": str(uuid.uuid4()), "type": "turn"})
            await agent.configure("unbind")
            self.assertFalse(agent.status()["bound"])
            self.assertEqual(agent.outbox.pending(), ([], []))

    async def test_runtime_restart_turns_inflight_command_into_durable_rejection(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "runtime.sqlite3"
            queue = runtime.Outbox(path)
            ident = str(uuid.uuid4())
            self.assertTrue(
                queue.accept_command(
                    ident, {"id": ident, "type": "start", "prompt": "private"}
                )
            )
            queue.close()
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            self.assertEqual(
                agent.outbox.receipt(ident)["error"],
                "Command interrupted during restart",
            )
            self.assertEqual(agent.outbox.unfinished_commands(), [])

    async def test_runtime_ignores_non_uuid4_command_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            invalid_ids = (
                str(uuid.uuid1()),
                uuid.uuid4().hex,
                "{" + str(uuid.uuid4()) + "}",
                "urn:uuid:" + str(uuid.uuid4()),
            )
            for invalid_id in invalid_ids:
                await agent.command({"id": invalid_id, "type": "start"}, self.binding())
                self.assertIsNone(agent.outbox.receipt(invalid_id))
            self.assertEqual(agent.outbox.pending()[1], [])

    async def test_command_replay_validation_and_denials_are_receipted_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = SimpleNamespace(
                key="echo-a",
                kind="echo",
                command="",
                catalog={"m1": object()},
                default="m1",
            )

            class Host:
                def __init__(self):
                    self.active = {}

                async def request(self, *_args):
                    raise AssertionError("rejected command reached Host")

            host = Host()
            agent = self.make_runtime(temporary, {"echo-a": profile}, {"echo-a": host})
            self.addAsyncCleanup(agent.close)
            binding = self.binding()
            agent.policies["echo-a"] = {
                "agentId": "echo-a",
                "enabled": True,
                "allowedModels": ["m1"],
            }
            for command in (None, {}, {"id": 12}, {"id": "not-uuid", "type": "start"}):
                await agent.command(command, binding)
            ident = str(uuid.uuid4())
            await agent.command(
                {"id": ident, "type": "start", "expiresAt": "2000-01-01T00:00:00Z"},
                binding,
            )
            self.assertEqual(agent.outbox.receipt(ident)["error"], "Command rejected")
            cases = [
                {"type": "start", "prompt": " "},
                {"type": "start", "prompt": "ok", "model": "not-allowed"},
                {"type": "start", "prompt": "ok", "model": "m1", "taskId": "x" * 513},
                {"type": "start", "prompt": "ok", "model": "m1", "threadId": "foreign"},
                {"type": "unknown"},
            ]
            for partial in cases:
                command_id = str(uuid.uuid4())
                await agent.command(
                    {
                        "id": command_id,
                        "agentId": "echo-a",
                        "expiresAt": "2099-01-01T00:00:00Z",
                        **partial,
                    },
                    binding,
                )
                self.assertEqual(agent.outbox.receipt(command_id)["status"], "rejected")
            replay_id = str(uuid.uuid4())
            agent.outbox.accept_command(replay_id, {"id": replay_id, "type": "start"})
            await agent.command({"id": replay_id, "type": "start"}, binding)
            self.assertEqual(
                agent.outbox.receipt(replay_id)["error"], "Invalid command"
            )
            receipt_id = str(uuid.uuid4())
            result = {"id": receipt_id, "status": "rejected", "error": "prior"}
            agent.outbox.accept_command(receipt_id, {"id": receipt_id, "type": "start"})
            agent.outbox.add_receipt(result)
            await agent.command({"id": receipt_id, "type": "start"}, binding)
            self.assertEqual(agent.outbox.receipt(receipt_id), result)

    async def test_command_resume_cancel_and_host_errors_use_scoped_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = SimpleNamespace(
                key="echo-a",
                kind="echo",
                command="",
                catalog={"m1": object()},
                default="m1",
            )

            class Host:
                def __init__(self):
                    self.active = {"thread-owned": object()}
                    self.calls = []

                def disconnect(self, _connection):
                    pass

                async def request(self, connection, method, params):
                    self.calls.append((method, params))
                    if method == "thread/start":
                        raise ValueError("synthetic denied start")
                    if method == "thread/resume":
                        return {}
                    if method == "turn/start":
                        return {"turn": {"id": "turn-owned"}}
                    if method == "turn/interrupt":
                        return {}
                    raise AssertionError(method)

            host = Host()
            agent = self.make_runtime(temporary, {"echo-a": profile}, {"echo-a": host})
            self.addAsyncCleanup(agent.close)
            binding = self.binding()
            agent.policies["echo-a"] = {
                "agentId": "echo-a",
                "enabled": True,
                "allowedModels": ["m1"],
            }
            agent.outbox.save_thread("echo-a", "thread-owned", "old-task")
            failed_start = str(uuid.uuid4())
            await agent.command(
                {
                    "id": failed_start,
                    "type": "start",
                    "agentId": "echo-a",
                    "prompt": "new thread",
                    "model": "m1",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(failed_start)["status"], "rejected")
            reused_connection = runtime.RuntimeConnection(
                agent, host, "echo-a", "old-task"
            )
            reused_connection.thread_id = "thread-owned"
            agent.connections[("echo-a", "thread-owned")] = reused_connection
            start_id = str(uuid.uuid4())
            await agent.command(
                {
                    "id": start_id,
                    "type": "start",
                    "agentId": "echo-a",
                    "taskId": "new-task",
                    "threadId": "thread-owned",
                    "prompt": "continue",
                    "model": "m1",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(start_id)["threadId"], "thread-owned")
            self.assertEqual(
                [method for method, _ in host.calls],
                ["thread/start", "thread/resume", "turn/start"],
            )
            connection = agent.connections[("echo-a", "thread-owned")]
            self.assertIs(connection, reused_connection)
            self.assertEqual(connection.task_id, "new-task")
            connection.turn_id = "turn-owned"
            cancel_id = str(uuid.uuid4())
            await agent.command(
                {
                    "id": cancel_id,
                    "type": "cancel",
                    "agentId": "echo-a",
                    "taskId": "new-task",
                    "threadId": "thread-owned",
                    "turnId": "turn-owned",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(cancel_id)["status"], "accepted")
            await agent.configure("disconnect")
            self.assertTrue(reused_connection.closed)
            self.assertNotIn(("echo-a", "thread-owned"), agent.connections)
            resumed_after_disconnect = str(uuid.uuid4())
            await agent.command(
                {
                    "id": resumed_after_disconnect,
                    "type": "start",
                    "agentId": "echo-a",
                    "taskId": "after-disconnect-task",
                    "threadId": "thread-owned",
                    "prompt": "continue after disconnect",
                    "model": "m1",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(
                agent.outbox.receipt(resumed_after_disconnect)["status"],
                "accepted",
            )
            replacement_connection = agent.connections[("echo-a", "thread-owned")]
            self.assertIsNot(replacement_connection, reused_connection)
            self.assertEqual(replacement_connection.task_id, "after-disconnect-task")
            bad_cancel = str(uuid.uuid4())
            await agent.command(
                {
                    "id": bad_cancel,
                    "type": "cancel",
                    "agentId": "echo-a",
                    "taskId": "wrong-task",
                    "threadId": "thread-owned",
                    "turnId": "turn-owned",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(bad_cancel)["status"], "rejected")
            missing_cancel = str(uuid.uuid4())
            await agent.command(
                {
                    "id": missing_cancel,
                    "type": "cancel",
                    "agentId": "echo-a",
                    "taskId": "new-task",
                    "threadId": "missing",
                    "turnId": "turn-owned",
                    "expiresAt": "2099-01-01T00:00:00Z",
                },
                binding,
            )
            self.assertEqual(agent.outbox.receipt(missing_cancel)["status"], "rejected")

    async def test_inventory_only_includes_allowlisted_profiles_and_reports_disabled_host(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            project = root / "project"
            project.mkdir()
            allowed = Profile(
                "echo-a", "echo", "Echo A", "", project, ("echo/default",), {}
            )
            hidden = Profile(
                "echo-b", "echo", "Echo B", "", project, ("echo/default",), {}
            )
            agent = self.make_runtime(root, {"echo-a": allowed, "echo-b": hidden}, {})
            self.addAsyncCleanup(agent.close)
            reports = agent.agents({"allowedAgents": ["echo-a"], "allowedModels": {}})
            self.assertEqual([row["id"] for row in reports], ["echo-a"])
            self.assertTrue(reports[0]["available"])
            self.assertFalse(reports[0]["enabled"])
            self.assertEqual(reports[0]["status"], "disabled")

    async def test_run_acknowledges_only_sent_ids_and_applies_atomic_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            agent.binding.save(self.binding())
            sent = str(uuid.uuid4())
            unsent = str(uuid.uuid4())
            never_sent = str(uuid.uuid4())
            agent.outbox.add_event({"id": sent, "type": "turn"})
            agent.outbox.add_event({"id": unsent, "type": "turn"})
            policy = {"agentId": "echo-a", "enabled": False, "allowedModels": []}

            class SyncClient:
                def __init__(self, _binding):
                    pass

                async def post_async(self, body):
                    agent.binding.save({**self.binding_value, "enabled": False})
                    return {
                        "ack": [sent, never_sent],
                        "policyVersion": 1,
                        "policies": [policy],
                        "commands": [{"id": str(uuid.uuid4()), "type": "bad-command"}],
                    }

            SyncClient.binding_value = self.binding()
            commands_seen = []

            async def record_command(command, _binding):
                commands_seen.append(command)

            agent.command = record_command
            with patch.object(runtime, "SyncClient", SyncClient):
                await agent.run()
            self.assertEqual([row["id"] for row in agent.outbox.pending()[0]], [unsent])
            self.assertEqual(agent.outbox.policy_version(), 1)
            self.assertEqual(agent.policies["echo-a"], policy)
            self.assertIsNotNone(agent.status()["lastSyncAt"])
            self.assertEqual(agent.status()["syncFailures"], 0)
            self.assertEqual(len(commands_seen), 1)

    async def test_run_revoked_device_clears_binding_outbox_and_connections(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            agent.binding.save(self.binding())
            agent.outbox.add_event({"id": str(uuid.uuid4()), "type": "turn"})

            class SyncClient:
                def __init__(self, _binding):
                    pass

                async def post_async(self, _body):
                    raise runtime.RuntimeUnauthorized("synthetic revoke")

            with patch.object(runtime, "SyncClient", SyncClient):
                await agent.run()
            self.assertIsNone(agent.binding.load())
            self.assertEqual(agent.outbox.pending(), ([], []))

    async def test_run_transport_error_uses_retry_path_and_cleans_tasks(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            agent.binding.save(self.binding())
            calls = []

            class SyncClient:
                def __init__(self, _binding):
                    pass

                async def post_async(self, _body):
                    raise RuntimeError("synthetic offline")

            async def stop_retry(_seconds):
                calls.append("backoff")
                raise asyncio.CancelledError

            with (
                patch.object(runtime, "SyncClient", SyncClient),
                patch.object(runtime.asyncio, "sleep", stop_retry),
                self.assertRaises(asyncio.CancelledError),
            ):
                await agent.run()
            self.assertEqual(calls, ["backoff"])
            self.assertEqual(agent.status()["syncFailures"], 1)
            self.assertIsNone(agent.status()["lastSyncAt"])
            self.assertNotIn("synthetic offline", str(agent.status()))

    async def test_run_cancellation_cancels_long_poll_tasks(self):
        started = asyncio.Event()

        class SyncClient:
            def __init__(self, _binding):
                pass

            async def post_async(self, _body):
                started.set()
                await asyncio.Event().wait()

        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            agent.binding.save(self.binding())
            with patch.object(runtime, "SyncClient", SyncClient):
                task = asyncio.create_task(agent.run())
                await asyncio.wait_for(started.wait(), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_apply_response_rejects_stale_and_malformed_policy_batches(self):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            binding = self.binding()
            for response in (
                {"policyVersion": True, "policies": [], "commands": []},
                {"policyVersion": -1, "policies": [], "commands": []},
                {"policyVersion": 1, "policies": {}, "commands": []},
                {"policyVersion": 1, "policies": [None], "commands": []},
                {
                    "policyVersion": 1,
                    "policies": [
                        {"agentId": "echo-a", "enabled": 1, "allowedModels": []}
                    ],
                    "commands": [],
                },
                {
                    "policyVersion": 1,
                    "policies": [
                        {"agentId": "echo-a", "enabled": True, "allowedModels": [1]}
                    ],
                    "commands": [],
                },
                {
                    "policyVersion": 1,
                    "policies": [
                        {"agentId": "echo-a", "enabled": True, "allowedModels": []},
                        {"agentId": "echo-a", "enabled": True, "allowedModels": []},
                    ],
                    "commands": [],
                },
            ):
                self.assertEqual(agent.apply_response(response, binding), [])
                self.assertEqual(agent.outbox.policy_version(), 0)
            commands = [{"id": str(uuid.uuid4()), "type": "start"}]
            self.assertEqual(
                agent.apply_response(
                    {"policyVersion": 1, "policies": [], "commands": commands}, binding
                ),
                commands,
            )
            self.assertFalse(agent.policies["echo-a"]["enabled"])
            self.assertEqual(
                agent.apply_response(
                    {"policyVersion": 0, "policies": [], "commands": commands}, binding
                ),
                [],
            )
            self.assertEqual(agent.outbox.policy_version(), 1)

    async def test_turn_notice_content_opt_in_redaction_and_invalid_identity(self):
        with tempfile.TemporaryDirectory() as temporary:

            class Store:
                def read(self, _thread_id):
                    return ({"model": "echo-model", "name": "secret=title"}, None)

                def turns(self, _thread_id):
                    return [
                        {
                            "id": "turn-1",
                            "items": [
                                {"type": "userMessage", "text": "password=user-secret"},
                                {
                                    "type": "agentMessage",
                                    "text": "Bearer assistant-secret-012345",
                                },
                            ],
                        }
                    ]

            profile = SimpleNamespace(
                key="echo-a",
                kind="echo",
                label="Echo",
                command="",
                catalog={"echo-model": object()},
            )
            host = SimpleNamespace(active={}, store=Store())
            agent = self.make_runtime(temporary, {"echo-a": profile}, {"echo-a": host})
            self.addAsyncCleanup(agent.close)
            connection = runtime.RuntimeConnection(agent, host, "echo-a", "task-1")
            agent.binding.save({**self.binding(), "shareContent": True})
            connection.thread_id = "thread-1"
            request_id = str(uuid.uuid4())
            connection.request_id(request_id)
            agent.turn_notice(
                connection, "completed", {"id": "turn-1", "durationMs": 2}
            )
            event = agent.outbox.pending()[0][-1]
            self.assertEqual(event["model"], "echo-model")
            self.assertEqual(event["userText"], "[redacted]")
            self.assertEqual(event["assistantText"], "[redacted]")
            self.assertEqual(event["title"], "[redacted]")
            self.assertEqual(event["requestIds"], [request_id])
            self.assertEqual(connection.request_ids, [])
            connection.thread_id = None
            agent.turn_notice(connection, "completed", {"id": None})
            self.assertEqual(len(agent.outbox.pending()[0]), 1)

    async def test_turn_notice_reads_rpc_text_content_and_omits_attachments_and_tools(self):
        with tempfile.TemporaryDirectory() as temporary:
            user = protocol.user_item("hello agwd_" + "synthetic" * 4 + " world", "client-1")
            user["content"].append({"type": "localImage", "path": "/private/attachment.png"})

            class Store:
                def read(self, _thread_id):
                    return ({"model": "gpt-6-luna", "name": "safe title"}, None)

                def turns(self, _thread_id):
                    return [{
                        "id": "turn-content",
                        "items": [
                            user,
                            {"type": "commandExecution", "text": "private tool output"},
                            {"type": "agentMessage", "text": "AGW-LOCAL-OK-7194"},
                        ],
                    }]

            profile = SimpleNamespace(key="freehand", kind="freehand", command="")
            host = SimpleNamespace(active={}, profile=profile, store=Store())
            agent = self.make_runtime(temporary, {"freehand": profile}, {"freehand": host})
            self.addAsyncCleanup(agent.close)
            agent.binding.save({**self.binding(), "allowedAgents": ["freehand"], "allowedModels": {"freehand": ["gpt-6-luna"]}, "shareContent": True})
            connection = runtime.RuntimeConnection(agent, host, "freehand", "task-content")
            connection.thread_id = "thread-content"

            agent.turn_notice(connection, "completed", {"id": "turn-content", "durationMs": 10})

            event = agent.outbox.pending()[0][-1]
            self.assertEqual(event["userText"], "hello [redacted] world")
            self.assertEqual(event["assistantText"], "AGW-LOCAL-OK-7194")
            self.assertNotIn("private tool output", json.dumps(event))
            self.assertNotIn("attachment.png", json.dumps(event))

    async def test_turn_notice_without_binding_or_with_unreadable_store_is_safe(self):
        with tempfile.TemporaryDirectory() as temporary:

            class Store:
                def read(self, _thread_id):
                    raise OSError("synthetic missing thread")

                def turns(self, _thread_id):
                    return []

            profile = SimpleNamespace(
                key="echo-a", kind="echo", label="Echo", command="", catalog={}
            )
            host = SimpleNamespace(active={}, store=Store())
            agent = self.make_runtime(temporary, {"echo-a": profile}, {"echo-a": host})
            self.addAsyncCleanup(agent.close)
            connection = runtime.RuntimeConnection(agent, host, "echo-a")
            connection.thread_id = "thread-1"
            agent.turn_notice(connection, "inProgress", {"id": "turn-1"})
            self.assertEqual(agent.outbox.pending()[0], [])
            agent.binding.save({**self.binding(), "shareContent": True})
            agent.turn_notice(connection, "completed", {"id": "turn-1"})
            event = agent.outbox.pending()[0][0]
            self.assertEqual(event["userText"], "")
            self.assertEqual(event["assistantText"], "")
            self.assertNotIn("title", event)

    async def test_host_offline_turn_notice_never_exports_unavailable_thread_content(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            agent.binding.save({**self.binding(), "shareContent": True})
            connection = runtime.RuntimeConnection(agent, None, "echo-a", "task-1")
            connection.thread_id = "thread-owned"
            agent.turn_notice(
                connection,
                "completed",
                {"id": "turn-1", "userText": "private prompt"},
            )
            events = agent.outbox.pending()[0]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["taskId"], "task-1")
            self.assertEqual(events[0]["threadId"], "thread-owned")
            self.assertNotIn("userText", events[0])
            self.assertNotIn("assistantText", events[0])
            self.assertNotIn("title", events[0])

    async def test_approval_notice_and_resolution_drop_invalid_or_disabled_requests(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            agent = self.make_runtime(temporary)
            self.addAsyncCleanup(agent.close)
            connection = SimpleNamespace(agent_id="echo-a", task_id=None)
            invalid = "agw-11111111-1111-4111-8111-111111111111"
            cases = (
                (None, {"threadId": "t", "turnId": "u", "command": "echo ok"}),
                (
                    "wrong-prefix",
                    {"threadId": "t", "turnId": "u", "command": "echo ok"},
                ),
                (
                    "agw-not-uuid",
                    {"threadId": "t", "turnId": "u", "command": "echo ok"},
                ),
                (invalid, {"threadId": "t", "command": "echo ok"}),
            )
            for approval_id, params in cases:
                agent.approval_notice(connection, approval_id, params)
            agent.binding.save(self.binding(False))
            agent.approval_notice(
                connection,
                invalid,
                {"threadId": "t", "turnId": "u", "command": "echo ok"},
            )
            self.assertEqual(agent.approvals, {})
            self.assertEqual(agent.outbox.pending()[0], [])
            agent.approval_resolved(connection, "missing")
            self.assertEqual(runtime.Runtime._expires(None), 0)
            self.assertEqual(runtime.Runtime._expires("x" * 65), 0)
            self.assertEqual(runtime.Runtime._expires("not-a-date"), 0)
            self.assertGreater(runtime.Runtime._expires("2099-01-01T00:00:00Z"), 0)

    async def test_runtime_connection_routes_host_lifecycle_and_request_ids(self):
        calls = []

        class RuntimeRecorder:
            def turn_notice(self, connection, status, turn):
                calls.append(("turn", status, turn))

            def approval_notice(self, connection, approval_id, params):
                calls.append(("approval", approval_id, params))

            def approval_resolved(self, connection, approval_id):
                calls.append(("resolved", approval_id))

        class Host:
            def disconnect(self, connection):
                calls.append(("disconnect", connection))

        connection = runtime.RuntimeConnection(
            RuntimeRecorder(), Host(), "echo-a", "task-1"
        )
        await connection(None)
        await connection(
            {
                "method": "turn/started",
                "params": {"threadId": "thread-1", "turn": {"id": "turn-1"}},
            }
        )
        await connection(
            {
                "method": "turn/completed",
                "params": {"threadId": "thread-1", "turn": {"status": "completed"}},
            }
        )
        await connection(
            {
                "id": "agw-request",
                "method": "item/commandExecution/requestApproval",
                "params": {},
            }
        )
        calls_before_non_string_approval = len(calls)
        await connection(
            {
                "id": 123,
                "method": "item/commandExecution/requestApproval",
                "params": {},
            }
        )
        self.assertEqual(len(calls), calls_before_non_string_approval)
        await connection(
            {
                "id": "approval",
                "method": "item/commandExecution/requestApproval",
                "params": {},
            }
        )
        await connection(
            {"method": "serverRequest/resolved", "params": {"requestId": 123}}
        )
        await connection(
            {"method": "serverRequest/resolved", "params": {"requestId": "approval"}}
        )
        self.assertEqual(connection.thread_id, "thread-1")
        self.assertEqual(connection.turn_id, "turn-1")
        valid = str(uuid.uuid4())
        connection.request_id("bad")
        connection.request_id(valid)
        connection.request_id(valid)
        for _ in range(70):
            connection.request_id(str(uuid.uuid4()))
        self.assertEqual(len(connection.request_ids), 64)
        self.assertEqual(len([row for row in calls if row[0] == "turn"]), 2)
        self.assertEqual(len([row for row in calls if row[0] == "approval"]), 2)
        connection.close()
        self.assertTrue(connection.closed)
        self.assertEqual(calls[-1][0], "disconnect")
        count = len(calls)
        await connection({"method": "turn/started", "params": {"threadId": "late"}})
        self.assertEqual(len(calls), count)


if __name__ == "__main__":
    unittest.main()
