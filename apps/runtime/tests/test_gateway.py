import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw import config, engine, service
from agw.backend import Backend
from agw.engine import Host
from agw.protocol import new_thread
from agw.store import uid


class Client:
    def __init__(self):
        self.events = []

    async def __call__(self, msg):
        self.events.append(json.loads(json.dumps(msg)))

    async def get(self, method):
        async with asyncio.timeout(3):
            while True:
                for e in self.events:
                    if e.get("method") == method:
                        return e
                await asyncio.sleep(0.01)


class Fixture(Backend):
    capabilities = frozenset({"steer", "approve", "resume"})

    async def run(self, prompt, emit, approve):
        self.resumed = self.ctx.session_id
        await emit({"type": "session", "id": "original"})
        if prompt == "wait":
            self.started = asyncio.Event()
            self.started.set()
            await asyncio.Event().wait()
        if prompt == "ask":
            answer = await approve({"command": "write demo.txt"})
            prompt = "accepted" if answer else "denied"
        await emit({"type": "progress", "text": "internal"})
        await emit({"type": "text", "delta": prompt})

    async def steer(self, text):
        self.steered = text
        if not hasattr(self, "steer_calls"):
            self.steer_calls = []
        self.steer_calls.append(text)


class Gateway(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = self.root / "state"
        for mod in [config, engine, service]:
            self.enterContext(patch.object(mod, "HOME", home))
        self.enterContext(patch.dict(os.environ, AGW_HOME=str(home)))
        self.cfg = config.Config(config.init())
        self.p = self.cfg.profiles["echo-a"]
        self.client = Client()
        self.h = Host(self.cfg, self.p, "local", {}, Fixture)
        self.key = (await self.ask("thread/start"))["thread"]["id"]

    async def asyncTearDown(self):
        if not self.h.closed:
            await self.h.close()

    async def ask(self, method, **p):
        return await self.h.request(self.client, method, p)

    async def send(self, prompt, client="abc"):
        return (
            await self.ask(
                "turn/start",
                threadId=self.key,
                clientUserMessageId=client,
                input=[{"type": "text", "text": prompt}],
            )
        )["turn"]

    async def done(self):
        async with asyncio.timeout(3):
            while self.h.active:
                await asyncio.sleep(0.01)
        return self.h.store.turns(self.key)[-1]

    async def test_native_missing_thread_responses(self):
        key = uid()
        for method, prefix in (("thread/read", "thread not loaded: "),
                               ("thread/turns/list", "thread not loaded: "),
                               ("thread/resume", "no rollout found for thread id ")):
            code = await self.h.handle(self.client, dict(id=1, method=method, params=dict(threadId=key)))
            self.assertEqual(code, -32600)
            self.assertEqual(self.client.events[-1]["error"], dict(code=code, message=prefix + key))

    async def test_scoped_item_reads_keep_snapshot_boundaries(self):
        async def submit(tag):
            await self.send(tag, tag)
            return await self.done()

        first, second = await submit("one"), await submit("two")
        opts = dict(threadId=self.key, sortDirection="desc")
        head = (await self.ask("thread/items/list", **opts))["backwardsCursor"]
        with patch.object(self.h.store, "turns", side_effect=AssertionError("full history read")):
            page = await self.ask("thread/items/list", **opts, turnId=first["id"], cursor=head, limit=1)
            self.assertEqual(page["data"][0]["item"], first["items"][-1])
            rest = await self.ask("thread/items/list", **opts, turnId=first["id"], cursor=page["nextCursor"])
            self.assertEqual(rest["data"][0]["item"], first["items"][0])
            scoped = await self.ask("thread/items/read", threadId=self.key, turnId=second["id"],
                                    itemIds=[second["items"][0]["id"]])
            self.assertEqual(scoped["data"][0]["item"], second["items"][0])
        third = await submit("three")
        later = await self.ask("thread/items/list", **opts, turnId=third["id"], cursor=head)
        self.assertEqual(later["data"], [])
        older = await self.ask("thread/items/list", **opts, turnId=first["id"], cursor=head)
        self.assertEqual([r["item"] for r in older["data"]], first["items"][::-1])
        self.assertIsNone(self.h.store.turn("another-thread", first["id"]))

    async def test_history_reverse_cursor_and_item_times(self):
        for i in range(3):
            await self.send("hi", str(i))
            await self.done()
        turns = self.h.store.turns(self.key)
        for method, filters in (("thread/turns/list", {}), ("thread/items/list", {}),
                                ("thread/items/list", dict(turnId=turns[0]["id"]))):
            def ids(page):
                return [entry.get("item", entry)["id"] for entry in page["data"]]
            opts = dict(threadId=self.key, **filters)
            first = await self.ask(method, **opts, limit=1, sortDirection="desc")
            self.assertTrue(first["backwardsCursor"])
            second = await self.ask(method, **opts, limit=1, sortDirection="desc", cursor=first["nextCursor"])
            reverse = await self.ask(method, **opts, limit=2, sortDirection="asc", cursor=second["backwardsCursor"])
            self.assertEqual(ids(reverse), ids(second) + ids(first))
        entries = (await self.ask("thread/items/list", threadId=self.key))["data"]
        events = {(e["method"], e["params"]["item"]["id"]): e["params"] for e in self.client.events
                  if e.get("method") in ("item/started", "item/completed")}
        for entry in entries:
            ident = entry["item"]["id"]
            for method, field in (("item/started", "startedAtMs"), ("item/completed", "completedAtMs")):
                self.assertEqual(entry[field], events[method, ident][field])
                self.assertEqual(entry["item"][field], entry[field])
            self.assertLessEqual(entry["startedAtMs"], entry["completedAtMs"])
        by_id = await self.ask("thread/items/read", threadId=self.key, turnId=turns[0]["id"],
                               itemIds=[entries[0]["item"]["id"]])
        self.assertEqual(by_id["data"], entries[:1])

    async def test_shared_resume_and_completion(self):
        paused, release = asyncio.Event(), asyncio.Event()

        class Split(Fixture):
            async def run(self, prompt, emit, approve):
                await emit({"type": "text", "delta": "before "})
                paused.set()
                await release.wait()
                await emit({"type": "text", "delta": "after"})

        self.h.factory = Split
        for mode in ("paginated", "legacy"):
            with self.subTest(mode=mode):
                paused.clear()
                release.clear()
                self.key = (await self.ask("thread/start", historyMode=mode))["thread"]["id"]
                turn = await self.send("split")
                peer = Client()
                try:
                    await asyncio.wait_for(paused.wait(), 2)
                    await self.h.handle(peer, dict(id=1, method="thread/resume",
                                                   params=dict(threadId=self.key, excludeTurns=True)))
                    self.assertEqual(peer.events[0]["id"], 1)
                    starts = [e["params"] for e in peer.events if e.get("method") == "item/started"]
                    self.assertEqual([s["item"]["text"] for s in starts], ["before "])
                    self.assertEqual(starts[0]["turnId"], turn["id"])
                finally:
                    release.set()
                    saved = await self.done()
                notice = (await peer.get("turn/completed"))["params"]["turn"]
                self.assertEqual(notice["items"][-1]["text"], "before after")
                self.assertEqual(notice["items"][-1]["id"], starts[0]["item"]["id"])
                self.assertEqual(len(saved["items"]), 2)
                if mode == "paginated":
                    self.assertEqual(notice["itemsView"], "summary")
                    self.assertEqual(notice["items"], saved["items"][-1:])
                    resumed = await self.ask("thread/resume", threadId=self.key, excludeTurns=True)
                    heads = await self.ask("thread/turns/list", threadId=self.key, itemsView="notLoaded")
                    self.assertTrue(resumed["itemsRevision"])
                    self.assertEqual(resumed["itemsRevision"], heads["itemsRevision"])
                else:
                    self.assertEqual(notice, saved)

    async def test_history_resume_and_dedup(self):
        turn = await self.send("first")
        self.assertEqual((await self.done())["status"], "completed")
        self.assertNotIn("internal", json.dumps(self.client.events))
        await self.h.close()
        self.h = Host(self.cfg, self.p, "local", {}, Fixture)
        self.assertEqual((await self.send("duplicate"))["id"], turn["id"])
        await self.send("second", "second")
        await self.done()
        self.assertEqual(self.h.engines[self.key].resumed, "original")
        page = await self.ask("thread/turns/list", threadId=self.key, limit=1)
        self.assertEqual(len(page["data"]), 1)
        next_page = await self.ask(
            "thread/turns/list", threadId=self.key, cursor=page["nextCursor"]
        )
        self.assertEqual(next_page["data"][0]["id"], turn["id"])
        await self.ask("thread/archive", threadId=self.key)
        self.assertEqual((await self.ask("thread/list"))["data"], [])
        await self.ask("thread/unarchive", threadId=self.key)
        self.assertEqual(
            len(
                (await self.ask("thread/resume", threadId=self.key))["thread"]["turns"]
            ),
            2,
        )

    async def test_crash_recovery(self):
        self.h.store.begin(
            self.h.store.read(self.key)[0],
            dict(id=uid(), items=[], status="inProgress"),
            "pending",
        )
        await self.h.close()
        self.h = Host(self.cfg, self.p, "local", {}, Fixture)
        self.assertEqual(self.h.store.turns(self.key)[0]["status"], "interrupted")
        self.assertFalse(self.h.engines)

    async def test_host_and_account_isolation(self):
        for key, account in [("echo-b", "local"), ("echo-a", "other")]:
            h = Host(self.cfg, self.cfg.profiles[key], account, {})
            try:
                with self.assertRaises(ValueError):
                    await h.request(
                        self.client, "thread/resume", {"threadId": self.key}
                    )
            finally:
                await h.close()

    async def test_approval_once(self):
        await self.send("ask")
        event = await self.client.get("item/commandExecution/requestApproval")
        await self.h.handle(
            Client(), {"id": event["id"], "result": {"decision": "accept"}}
        )
        self.assertIn(self.key, self.h.active)
        await self.h.handle(
            self.client, {"id": event["id"], "result": {"decision": "accept"}}
        )
        self.assertEqual((await self.done())["items"][-1]["text"], "accepted")

    async def test_disconnected_denies_approval(self):
        await self.send("ask")
        await self.client.get("item/commandExecution/requestApproval")
        self.h.disconnect(self.client)
        self.assertEqual((await self.done())["items"][-1]["text"], "denied")
        self.assertFalse(self.h.approvals)

    async def test_steer_cancel(self):
        turn = await self.send("wait")
        await self.client.get("turn/started")
        with self.assertRaises(ValueError):
            await self.send("busy", "b")
        params = dict(
            threadId=self.key,
            expectedTurnId=turn["id"],
            clientUserMessageId="steer-once",
            input=[dict(type="text", text="extra")],
        )
        first = await self.ask("turn/steer", **params)
        duplicate = await self.ask("turn/steer", **params)
        self.assertEqual(first, duplicate)
        native = self.h.engines[self.key]
        self.assertEqual(native.steered, "extra")
        await asyncio.sleep(0.05)
        self.assertEqual(native.steer_calls, ["extra"])
        await self.ask("turn/interrupt", threadId=self.key, turnId=turn["id"])
        self.assertEqual((await self.done())["status"], "interrupted")
        with self.assertRaises(ValueError):
            await self.ask("turn/steer", **params)
        await self.h.close()
        self.h = Host(self.cfg, self.p, "local", {}, Fixture)
        await self.ask("thread/resume", threadId=self.key)
        await asyncio.sleep(0.05)
        self.assertFalse(self.h.active)
        self.assertFalse(self.h.engines)
        self.assertEqual(native.steer_calls, ["extra"])
        self.assertEqual(
            sum(m.get("method") == "turn/completed" for m in self.client.events), 1
        )

    async def test_host_actions(self):
        (self.p.root / "private").mkdir()
        (self.p.root / "out").symlink_to(self.root)
        (self.p.root / "ok").mkdir()
        for bad in ["../", ".env", "private", "out", "/", "~/.ssh", "beancount"]:
            with self.assertRaises((ValueError, OSError)):
                await self.ask("thread/start", cwd=bad)
        for cmd in [
            ["rm", "file"],
            ["bash", "-lc", "pwd; cat /etc/passwd"],
            ["ls", "../"],
        ]:
            with self.assertRaises(ValueError):
                await self.ask("command/exec", command=cmd)
        out = await self.ask("command/exec", command=["ls", "-1"])
        self.assertEqual(out["stdout"], "ok/\n")
        with self.assertRaises(NotImplementedError):
            await self.ask("fs/writeFile", path="file", dataBase64="xxx")
        with self.assertRaises(ValueError):
            await self.ask(
                "thread/settings/update", threadId=self.key, approvalPolicy="never"
            )

    @unittest.skipUnless(sys.platform == "darwin", "macOS worker profile")
    async def test_worker_boundary(self):
        p = self.cfg.profiles["opencode"]
        if not p.command:
            self.skipTest("OpenCode unavailable")
        state = config.mkdir(config.HOME / "workers" / p.key / "threads" / "test")
        ctx = p.context(new_thread(p, {}), state, None)
        (self.root / "outside").write_text("deny")
        (p.root / "ok").write_text("allow")
        (p.root / ".env").write_text("secret")
        (p.root / "private").mkdir()
        (p.root / "private" / "test").write_text("secret")
        (p.root / "link").symlink_to(self.root / "outside")
        for path, expected in [
            (p.root / "ok", True),
            (p.root / ".env", False),
            (p.root / "private/test", False),
            (p.root / "link", False),
            (self.root / "outside", False),
        ]:
            res = subprocess.run(
                ctx.argv("/bin/cat", str(path)),
                env=ctx.env,
                cwd=ctx.cwd,
                capture_output=True,
            )
            self.assertEqual(res.returncode == 0, expected, path.name)
        for path, expected in [
            (p.root / "new", True),
            (self.root / "bad", False),
            (p.root / ".env", False),
        ]:
            res = subprocess.run(
                ctx.argv("/usr/bin/touch", str(path)),
                env=ctx.env,
                cwd=ctx.cwd,
                capture_output=True,
            )
            self.assertEqual(res.returncode == 0, expected, path.name)

    async def test_queue_reorder_start_and_no_replay(self):
        async def add(value):
            p = await self.ask(
                "thread/queue/add",
                threadId=self.key,
                clientUserMessageId=value,
                input=[{"type": "text", "text": value}],
            )
            return p["queuedSubmission"]["id"]

        a, b = await add("a"), await add("b")
        self.assertEqual(a, await add("a"))
        await self.ask(
            "thread/queue/reorder", threadId=self.key, queuedSubmissionIds=[b, a]
        )
        await self.ask("thread/queue/start", threadId=self.key)
        result = await self.done()
        self.assertEqual(result["items"][-1]["text"], "b")
        self.assertEqual(
            len((await self.ask("thread/queue/list", threadId=self.key))["data"]), 1
        )
        self.assertNotIn(
            "queued", (await self.ask("thread/read", threadId=self.key))["thread"]
        )
        await self.ask("thread/queue/delete", threadId=self.key, queuedSubmissionId=a)
        self.assertEqual(
            (await self.ask("thread/queue/list", threadId=self.key))["data"], []
        )

    async def test_request_without_id_is_ignored_and_unknown_method_rejected(self):
        await self.h.handle(self.client, {"method": "thread/start", "params": {}})
        self.assertEqual(len(self.h.store.list()), 1)
        await self.h.handle(
            self.client, {"id": 1, "method": "remoteControl/pairing/start"}
        )
        self.assertEqual(self.client.events[-1]["error"]["code"], -32601)

    async def test_approval_timeout(self):
        self.cfg.approval = 0.04
        await self.send("ask")
        self.assertEqual((await self.done())["items"][-1]["text"], "denied")

    async def test_roots_cannot_be_swapped(self):
        path = self.p.root / "foo"
        path.mkdir()
        key = (await self.ask("thread/start", cwd=str(path)))["thread"]["id"]
        path.rmdir()
        path.symlink_to(self.root)
        with self.assertRaises(ValueError):
            await self.ask(
                "turn/start", threadId=key, input=[{"type": "text", "text": "no"}]
            )

    async def test_health_does_not_claim_sleep_gap(self):
        from agw.health import Health

        monitor = Health(config.HOME)
        row = dict(agents=[dict(id="echo-a", enabled=True, status="connected")])
        import time

        t = int(time.time())
        for offset in (0, 60, 1200, 1260):
            with patch("agw.health.time.time", return_value=t - 1260 + offset):
                monitor.next = 0
                monitor.sample(row)
        self.assertEqual(monitor.report()["echo-a"]["longestObservedSeconds"], 60)

    async def test_streaming_directory_query(self):
        out = await self.ask(
            "command/exec", command=["pwd"], streamStdoutStderr=True, processId="p"
        )
        self.assertEqual(out["exitCode"], 0)
        event = await self.client.get("command/exec/outputDelta")
        import base64

        self.assertEqual(
            base64.b64decode(event["params"]["deltaBase64"]).decode().strip(),
            str(self.p.root),
        )
