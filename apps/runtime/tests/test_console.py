import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from agw.service import Service


class ConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_required_and_admission_closed(self):
        service = Service.__new__(Service)
        service._draining = set()
        service.runtime = SimpleNamespace(cloud_only_hosts={})
        service.hosts = {"x": SimpleNamespace(active={"busy": True})}
        with self.assertRaises(RuntimeError):
            await service.control({"op": "prepare-stop"})
        service.hosts["x"].active.clear()
        self.assertTrue((await service.control({"op": "prepare-stop"}))["ready"])
        with self.assertRaises(RuntimeError):
            service.admission_count()

    async def test_cloud_session_metadata(self):
        service = Service.__new__(Service)
        service.hosts = {}
        host = SimpleNamespace(store=Mock(), active={})
        host.store.list.return_value = [{"id": "session", "updatedAt": 123, "preview": "secret"}]
        service.runtime = SimpleNamespace(cloud_only_hosts={"x": host})
        rows = await service.control({"op": "sessions", "host": "x"})
        self.assertEqual(rows, [{"id": "session", "agent": "x", "active": False, "updatedAt": 123}])

    async def test_approval_is_one_time_and_bound_to_turn(self):
        import asyncio
        import time
        service = Service.__new__(Service)
        future = asyncio.get_running_loop().create_future()
        owner = object()
        row = dict(approvalId="agw-123", threadId="thread", turnId="turn", command="pwd",
                   expiresAt=int(time.time()) + 30)
        host = SimpleNamespace(approvals={"agw-123": (owner, future)},
            approval_details={"agw-123": (owner, row)}, active={"thread": SimpleNamespace(turn={"id": "turn"})})
        service.runtime = SimpleNamespace(cloud_only_hosts={})
        service.hosts = {"test": host}
        op = dict(op="resolve-approval", host="test", approvalId="agw-123",
                  threadId="thread", turnId="turn", decision="accept")
        self.assertEqual((await service.control({"op": "approvals"}))[0]["command"], "pwd")
        with self.assertRaises(ValueError):
            await service.control({**op, "turnId": "wrong"})
        self.assertFalse(future.done())
        await service.control(op)
        self.assertTrue(future.result())
        with self.assertRaises(ValueError):
            await service.control(op)

    async def test_activity_never_exports_turn_body(self):
        from agw.store import Store
        store = Store(None)
        self.addCleanup(store.close)
        meta = dict(id="thread", model="demo", updatedAt=123, preview="private",
                    _tokenUsage={"total": {"totalTokens": 42}})
        store.new(meta)
        store.begin(meta, dict(id="turn", status="completed", durationMs=24, items=["private"]), None)
        service = Service.__new__(Service)
        service.hosts = {"test": SimpleNamespace(store=store)}
        service.runtime = SimpleNamespace(cloud_only_hosts={})
        rows = await service.control({"op": "activity"})
        self.assertEqual(rows[0]["tokens"], 42)
        self.assertEqual(rows[0]["durationMs"], 24)
        self.assertNotIn("private", str(rows))

    async def test_desktop_ack_updates_cloud(self):
        import asyncio
        import time
        from agw.runtime import Runtime
        service = Service.__new__(Service)
        runtime = Runtime.__new__(Runtime)
        runtime.cloud_only_hosts = {}
        runtime.outbox = Mock()
        runtime.wake_event = asyncio.Event()
        service.runtime = runtime
        owner = SimpleNamespace(agent_id="test", task_id="task")
        expiry = int(time.time()) + 30
        row = dict(approvalId="agw-123", threadId="thread", turnId="turn", command="pwd", expiresAt=expiry)
        runtime.approvals = {"agw-123": (owner, "thread", "turn", expiry, "pwd", "2099-01-01T00:00:00Z")}
        host = SimpleNamespace(approvals={"agw-123": (owner, asyncio.get_running_loop().create_future())},
            approval_details={"agw-123": (owner, row)}, active={"thread": SimpleNamespace(turn={"id": "turn"})})
        service.hosts = {"test": host}
        await service.control(dict(op="resolve-approval", host="test", approvalId="agw-123",
                                   threadId="thread", turnId="turn", decision="decline"))
        self.assertFalse(runtime.approvals)
        self.assertEqual(runtime.outbox.add_event.call_args.args[0]["status"], "declined")
