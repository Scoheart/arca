"""Shared App Server session operations against synthetic workers."""

import asyncio
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import assets, catalog, config, engine, session_ops
from agw.backend import Backend

BACKENDS = tuple(kind for kind in catalog.ADAPTERS if kind != "echo")


class Client:
    def __init__(self, host):
        self.host = host
        self.messages = []

    async def __call__(self, message):
        self.messages.append(json.loads(json.dumps(message)))


class SessionOpsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.gateway = self.base / "gateway"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.home),
                    "AGW_HOME": str(self.gateway),
                    "PATH": os.environ["PATH"],
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(config, "HOME", self.gateway))
        self.enterContext(patch.object(engine, "HOME", self.gateway))
        self.enterContext(patch.object(config, "sandbox", return_value=()))
        self.sequence = 0
        self.calls = []
        self.fail_once = set()

    @asynccontextmanager
    async def hosts(self, kind):
        project = self.base / "projects" / kind
        project.mkdir(parents=True)
        options = {}
        models = ("",)
        if kind == "freehand":
            models = ("openai/gpt-6-luna",)
            options = {
                "provider": "openai-responses",
                "api_base": "https://example.invalid/v1",
                "model_display_name": "GPT-6 Luna",
            }
        profile = config.Profile(kind, kind, kind, "/unused", project, models, options)
        calls, failed = self.calls, self.fail_once

        class SessionWorker(Backend):
            async def run(self, prompt, emit, approve):
                calls.append((kind, prompt, self.ctx.session_id, self.ctx.state))
                if "fail-once" in prompt and kind not in failed:
                    failed.add(kind)
                    raise RuntimeError("synthetic failure")
                if prompt == "wait-for-interrupt":
                    await asyncio.Event().wait()
                await emit({"type": "session", "id": f"synthetic-{kind}"})
                await emit({"type": "text", "delta": f"answer:{prompt}"})

        cfg = SimpleNamespace(limit=5, global_limit=30, approval=1, idle=60)
        live = [engine.Host(cfg, profile, "test", {}, SessionWorker)]
        try:
            yield live, project, profile, SessionWorker
        finally:
            if not live[-1].closed:
                await live[-1].close()

    async def rpc(self, host, client, method, **params):
        self.sequence += 1
        ident = self.sequence
        await host.handle(client, {"id": ident, "method": method, "params": params})
        return next(
            message for message in client.messages if message.get("id") == ident
        )

    async def result(self, host, client, method, **params):
        reply = await self.rpc(host, client, method, **params)
        self.assertNotIn("error", reply, f"{method}: {reply.get('error')}")
        return reply["result"]

    async def idle(self, host):
        async with asyncio.timeout(3):
            while host.active:
                await asyncio.sleep(0.005)

    async def start_turn(self, host, client, thread, message_id, text):
        reply = await self.result(
            host,
            client,
            "turn/start",
            threadId=thread,
            clientUserMessageId=message_id,
            input=[{"type": "text", "text": text}],
        )
        return reply["turn"]

    async def test_desktop_fork_is_a_writable_top_level_chat_even_after_archive(self):
        async with self.hosts("pi") as (live, project, profile, worker):
            host = live[-1]
            c = Client(host)
            source = (await self.result(host, c, "thread/start", cwd=str(project),
                                        historyMode="paginated"))["thread"]["id"]
            first = await self.start_turn(host, c, source, "first", "first message")
            await self.idle(host)
            await self.result(host, c, "thread/archive", threadId=source)
            original = host.store.read(source)
            fork = (await self.result(host, c, "thread/fork", threadId=source,
                                      cwd=None, model=None, reasoningEffort=None,
                                      threadSource="user", excludeTurns=True))["thread"]
            key = fork["id"]
            self.assertEqual(fork["turns"], [])
            started = next(m["params"]["thread"] for m in reversed(c.messages)
                           if m.get("method") == "thread/started")
            for t in (fork, started):
                self.assertIsNone(t["parentThreadId"])
                self.assertEqual(t["forkedFromId"], source)
                self.assertEqual(t["historyMode"], "paginated")
                self.assertEqual(t["preview"], "first message")
                self.assertEqual(t["name"], "first message")
                self.assertEqual(t["cwd"], str(project))
            # Simulate a Gateway fork persisted before the protocol fix.
            meta = host.store.read(key)[0]
            meta.update(parentThreadId=source, historyMode="legacy", preview="")
            host.store.save(meta)
            before = host.store.turns(key)
            await host.close()
            live.append(engine.Host(host.cfg, profile, "test", {}, worker))
            host = live[-1]
            c = Client(host)
            for field in ("ancestorThreadId", "parentThreadId"):
                self.assertFalse((await self.result(host, c, "thread/list", **{field:source}))["data"])
            row, = (await self.result(host, c, "thread/list"))["data"]
            self.assertEqual(row["id"], key)
            read = await self.result(host, c, "thread/read", threadId=key)
            resumed = await self.result(host, c, "thread/resume", threadId=key, excludeTurns=True)
            for t in (row, read["thread"], resumed["thread"]):
                self.assertIsNone(t["parentThreadId"])
                self.assertEqual(t["forkedFromId"], source)
                self.assertEqual(t["historyMode"], "paginated")
                self.assertEqual(t["preview"], "first message")
            self.assertTrue(resumed["turnsBackwardsCursor"])
            self.assertTrue(resumed["itemsBackwardsCursor"])
            self.assertEqual(before, host.store.turns(key))
            await self.start_turn(host, c, key, "next", "continue")
            await self.idle(host)
            self.assertEqual(len(host.store.turns(key)), 2)
            self.assertEqual(host.store.read(source), original)
            empty = await self.result(host, c, "thread/fork", threadId=source,
                                      beforeTurnId=first["id"])
            self.assertEqual(empty["thread"]["preview"], "")
            self.assertEqual(empty["thread"]["turns"], [])

    async def test_fork_replays_only_public_prefix_after_restart_for_all_backends(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, profile, worker):
                    host = live[-1]
                    client = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    first = await self.start_turn(
                        host, client, thread, "first", "opening public context"
                    )
                    await self.idle(host)

                    second = await self.start_turn(
                        host, client, thread, "second", "later public context"
                    )
                    await self.idle(host)

                    forked = await self.result(
                        host,
                        client,
                        "thread/fork",
                        threadId=thread,
                        lastTurnId=first["id"],
                    )
                    child = forked["thread"]["id"]
                    self.assertNotEqual(child, thread)
                    self.assertEqual(forked["thread"]["forkedFromId"], thread)
                    fork_turn = forked["thread"]["turns"][0]
                    self.assertNotEqual(fork_turn["id"], first["id"])
                    self.assertEqual(
                        fork_turn["items"][0]["content"][0]["text"],
                        "opening public context",
                    )
                    self.assertEqual(
                        [turn["id"] for turn in host.store.turns(thread)],
                        [first["id"], second["id"]],
                    )

                    await host.close()
                    live.append(engine.Host(host.cfg, profile, "test", {}, worker))
                    host = live[-1]
                    reconnect = Client(host)
                    resumed = await self.result(
                        host, reconnect, "thread/resume", threadId=child
                    )
                    self.assertEqual(len(resumed["thread"]["turns"]), 1)
                    self.assertIsNone(host.store.read(child)[1])
                    await self.start_turn(
                        host, reconnect, child, "child-first", "new child request"
                    )
                    await self.idle(host)
                    call = self.calls[-1]
                    self.assertIsNone(
                        call[2], "fork must not resume the parent's native session"
                    )
                    self.assertNotEqual(
                        call[3],
                        next(
                            c[3]
                            for c in self.calls
                            if c[0] == kind and c[1] == "opening public context"
                        ),
                    )
                    self.assertIn("opening public context", call[1])
                    self.assertNotIn("later public context", call[1])
                    self.assertIn("prior_public_conversation", call[1])
                    self.assertIn("current_user_input", call[1])
                    self.assertEqual(
                        [item["type"] for item in host.store.turns(child)[-1]["items"]],
                        ["userMessage", "agentMessage"],
                    )
                    await self.start_turn(
                        host, reconnect, child, "child-second", "followup after reset"
                    )
                    await self.idle(host)
                    self.assertNotIn("prior_public_conversation", self.calls[-1][1])

    async def test_revert_truncates_current_history_and_keeps_old_branch(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, _profile, _worker):
                    host = live[-1]
                    client = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    first = await self.start_turn(
                        host, client, thread, "first", "keep this"
                    )
                    await self.idle(host)
                    later = await self.start_turn(
                        host, client, thread, "later", "remove this"
                    )
                    await self.idle(host)
                    before = await self.result(
                        host,
                        client,
                        "thread/revert",
                        threadId=thread,
                        beforeTurnId=later["id"],
                    )
                    self.assertEqual(
                        [t["id"] for t in before["thread"]["turns"]], [first["id"]]
                    )
                    self.assertEqual(
                        [t["id"] for t in host.store.turns(thread)], [first["id"]]
                    )
                    branches = host.store.branches(thread)
                    self.assertTrue(
                        any(
                            [t["id"] for t in branch["turns"]]
                            == [first["id"], later["id"]]
                            for branch in branches
                        )
                    )
                    self.assertIsNone(host.store.read(thread)[1])
                    await self.start_turn(
                        host, client, thread, "after-revert", "continue revised branch"
                    )
                    await self.idle(host)
                    self.assertIn("keep this", self.calls[-1][1])
                    self.assertNotIn("remove this", self.calls[-1][1])

    async def test_goal_elicitation_and_review_share_persisted_turns(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, _profile, _worker):
                    host = live[-1]
                    client = Client(host)
                    other = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    rejected = await self.rpc(
                        host,
                        client,
                        "thread/goal/set",
                        threadId=thread,
                        origin="automatic",
                        objective="goal",
                    )
                    self.assertIn("error", rejected)
                    before_budget = host.store.read(thread)[0]
                    budget_reply = await self.rpc(
                        host,
                        client,
                        "thread/goal/set",
                        threadId=thread,
                        origin="user",
                        objective="finish synthetic task",
                        status="active",
                        tokenBudget=100,
                    )
                    self.assertIn("error", budget_reply)
                    self.assertEqual(host.store.read(thread)[0], before_budget)
                    goal = (
                        await self.result(
                            host,
                            client,
                            "thread/goal/set",
                            threadId=thread,
                            origin="user",
                            objective="finish synthetic task",
                            status="active",
                        )
                    )["goal"]
                    self.assertEqual(goal["objective"], "finish synthetic task")
                    self.assertEqual(goal["tokensUsed"], 0)
                    self.assertIsNone(goal["tokenBudget"])
                    current = await self.result(
                        host, other, "thread/goal/get", threadId=thread
                    )
                    self.assertEqual(current["goal"]["threadId"], thread)
                    paused = await self.result(
                        host,
                        client,
                        "thread/goal/set",
                        threadId=thread,
                        origin="user",
                        objective="finish synthetic task",
                        status="paused",
                    )
                    self.assertEqual(paused["goal"]["status"], "paused")
                    await self.start_turn(
                        host,
                        client,
                        thread,
                        "paused-goal-turn",
                        "ordinary request while goal paused",
                    )
                    await self.idle(host)
                    self.assertNotIn("finish synthetic task", self.calls[-1][1])
                    await self.result(
                        host,
                        client,
                        "thread/goal/set",
                        threadId=thread,
                        origin="user",
                        objective="finish synthetic task",
                        status="active",
                    )
                    self.assertEqual(
                        (
                            await self.result(
                                host,
                                client,
                                "thread/increment_elicitation",
                                threadId=thread,
                            )
                        ),
                        {"count": 1, "paused": False},
                    )
                    self.assertEqual(
                        (
                            await self.result(
                                host,
                                other,
                                "thread/decrement_elicitation",
                                threadId=thread,
                            )
                        ),
                        {"count": 0, "paused": False},
                    )
                    self.assertEqual(
                        (
                            await self.result(
                                host,
                                client,
                                "thread/decrement_elicitation",
                                threadId=thread,
                            )
                        ),
                        {"count": 0, "paused": False},
                    )
                    review = await self.result(
                        host,
                        client,
                        "review/start",
                        threadId=thread,
                        target={"type": "uncommittedChanges"},
                    )
                    self.assertEqual(review["reviewThreadId"], thread)
                    await self.idle(host)
                    self.assertEqual(
                        host.store.turns(thread)[-1]["id"], review["turn"]["id"]
                    )
                    self.assertIn("review", self.calls[-1][1].lower())
                    self.assertIn("finish synthetic task", self.calls[-1][1])
                    timed_goal = (
                        await self.result(
                            host, client, "thread/goal/get", threadId=thread
                        )
                    )["goal"]
                    self.assertIs(type(timed_goal["timeUsedSeconds"]), int)
                    self.assertGreaterEqual(timed_goal["timeUsedSeconds"], 0)
                    cleared = await self.result(
                        host,
                        client,
                        "thread/goal/clear",
                        threadId=thread,
                        origin="user",
                    )
                    self.assertTrue(cleared["cleared"])
                    self.assertIsNone(
                        (
                            await self.result(
                                host, client, "thread/goal/get", threadId=thread
                            )
                        )["goal"]
                    )

    async def test_failed_retry_keeps_replay_context_and_delete_rejects_active(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, _profile, _worker):
                    host = live[-1]
                    client = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    original = await self.start_turn(
                        host, client, thread, "original", "original public context"
                    )
                    await self.idle(host)
                    forked = await self.result(
                        host,
                        client,
                        "thread/fork",
                        threadId=thread,
                        lastTurnId=original["id"],
                    )
                    child = forked["thread"]["id"]
                    await self.start_turn(host, client, child, "failure", "fail-once")
                    await self.idle(host)
                    self.assertEqual(host.store.turns(child)[-1]["status"], "failed")
                    self.assertTrue(host.store.read(child)[0].get("_executionContext"))
                    await self.start_turn(host, client, child, "retry", "fail-once")
                    await self.idle(host)
                    self.assertIn("original public context", self.calls[-1][1])
                    self.assertEqual(host.store.turns(child)[-1]["status"], "completed")
                    active = await self.start_turn(
                        host, client, child, "wait", "wait-for-interrupt"
                    )
                    await asyncio.sleep(0.02)
                    self.assertIn(
                        "error",
                        await self.rpc(host, client, "thread/delete", threadId=child),
                    )
                    await self.result(
                        host,
                        client,
                        "turn/interrupt",
                        threadId=child,
                        turnId=active["id"],
                    )
                    await self.idle(host)
                    await self.result(host, client, "thread/delete", threadId=child)
                    with self.assertRaises(ValueError):
                        host.store.read(child)

    async def test_compact_keeps_archive_and_replays_bounded_context(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, _profile, _worker):
                    host = live[-1]
                    client = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    for index in range(10):
                        await self.start_turn(
                            host,
                            client,
                            thread,
                            f"turn-{index}",
                            f"public message {index}",
                        )
                        await self.idle(host)
                    before = [turn["id"] for turn in host.store.turns(thread)]
                    old_state = self.calls[-1][3]
                    await self.result(
                        host, client, "thread/compact/start", threadId=thread
                    )
                    self.assertEqual(
                        [turn["id"] for turn in host.store.turns(thread)], before
                    )
                    await self.start_turn(
                        host, client, thread, "after-compact", "continue after compact"
                    )
                    await self.idle(host)
                    call = self.calls[-1]
                    self.assertNotEqual(call[3], old_state)
                    self.assertIn("public message 9", call[1])
                    self.assertNotIn("public message 0", call[1])
                    self.assertIn("older public conversation omitted", call[1])
                    self.assertEqual(len(host.store.turns(thread)), 11)

    async def test_active_lifecycle_changes_reject_and_disconnect_clears_elicitation(
        self,
    ):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.hosts(kind) as (live, project, _profile, _worker):
                    host = live[-1]
                    client = Client(host)
                    thread = (
                        await self.result(
                            host, client, "thread/start", cwd=str(project)
                        )
                    )["thread"]["id"]
                    active = await self.start_turn(
                        host, client, thread, "active", "wait-for-interrupt"
                    )
                    await asyncio.sleep(0.02)
                    for method, params in (
                        ("thread/fork", {"threadId": thread}),
                        (
                            "thread/revert",
                            {"threadId": thread, "beforeTurnId": active["id"]},
                        ),
                        ("thread/compact/start", {"threadId": thread}),
                        ("thread/delete", {"threadId": thread}),
                    ):
                        self.assertIn(
                            "error",
                            await self.rpc(host, client, method, **params),
                            method,
                        )
                    self.assertEqual(
                        (
                            await self.result(
                                host,
                                client,
                                "thread/increment_elicitation",
                                threadId=thread,
                            )
                        )["count"],
                        1,
                    )
                    host.disconnect(client)
                    self.assertEqual(
                        (
                            await self.result(
                                host,
                                client,
                                "thread/decrement_elicitation",
                                threadId=thread,
                            )
                        )["count"],
                        0,
                    )
                    await self.result(
                        host,
                        client,
                        "turn/interrupt",
                        threadId=thread,
                        turnId=active["id"],
                    )
                    await self.idle(host)

    async def test_fork_asset_failure_rolls_back_child_and_worker_state(self):
        kind = BACKENDS[0]
        async with self.hosts(kind) as (live, project, _profile, _worker):
            host = live[-1]
            client = Client(host)
            thread = (
                await self.result(host, client, "thread/start", cwd=str(project))
            )["thread"]["id"]
            turn = await self.start_turn(host, client, thread, "seed", "seed")
            await self.idle(host)
            owner = (
                config.HOME / "workers" / host.profile.key / "threads" / host.account
            )
            with patch.object(
                assets, "fork_turn_refs", side_effect=ValueError("copy failed")
            ):
                response = await self.rpc(
                    host, client, "thread/fork", threadId=thread, lastTurnId=turn["id"]
                )
            self.assertIn("error", response)
            self.assertEqual(
                [row[0] for row in host.store.db.execute("SELECT id FROM threads")],
                [thread],
            )
            self.assertEqual([path.name for path in owner.iterdir()], [thread])

    async def test_turn_success_preserves_newer_meta_and_ignores_storage_failure(self):
        kind = BACKENDS[0]
        async with self.hosts(kind) as (live, project, _profile, _worker):
            host = live[-1]
            client = Client(host)
            thread = (
                await self.result(host, client, "thread/start", cwd=str(project))
            )["thread"]["id"]
            original, _native, _archived = host.store.read(thread)
            original["_executionContext"] = "old context"
            host.store.save(original)
            newer, _native, _archived = host.store.read(thread)
            newer["name"] = "renamed during turn"
            newer["goal"] = {
                "threadId": thread,
                "createdAt": 1,
                "objective": "new target",
                "status": "active",
                "timeUsedSeconds": 0,
                "tokensUsed": 0,
                "tokenBudget": None,
            }
            host.store.save(newer)
            session_ops.turn_succeeded(host, original)
            latest = host.store.read(thread)[0]
            self.assertEqual(latest["name"], "renamed during turn")
            self.assertEqual(latest["goal"]["objective"], "new target")
            self.assertNotIn("_executionContext", latest)
            identity = session_ops.goal_identity(latest["goal"])
            session_ops.turn_succeeded(
                host, latest, elapsed_ms=1600, active_goal=identity
            )
            self.assertEqual(host.store.read(thread)[0]["goal"]["timeUsedSeconds"], 1)
            latest = host.store.read(thread)[0]
            session_ops.turn_succeeded(
                host, latest, elapsed_ms=400, active_goal=identity
            )
            self.assertEqual(host.store.read(thread)[0]["goal"]["timeUsedSeconds"], 2)
            latest = host.store.read(thread)[0]
            latest["goal"]["status"] = "paused"
            host.store.save(latest)
            session_ops.turn_succeeded(
                host, latest, elapsed_ms=5000, active_goal=identity
            )
            self.assertEqual(host.store.read(thread)[0]["goal"]["timeUsedSeconds"], 2)

            stale, _native, _archived = host.store.read(thread)
            stale["_executionContext"] = "reused context"
            stale["_workerGeneration"] = "old-generation"
            host.store.save(stale)
            replacement, _native, _archived = host.store.read(thread)
            replacement["_workerGeneration"] = "new-generation"
            host.store.save(replacement)
            session_ops.turn_succeeded(host, stale)
            self.assertEqual(
                host.store.read(thread)[0]["_executionContext"], "reused context"
            )

            latest["_executionContext"] = "kept on db error"
            host.store.save(latest)
            with patch.object(host.store, "save", side_effect=OSError("disk")):
                session_ops.turn_succeeded(host, latest)
            self.assertEqual(
                host.store.read(thread)[0]["_executionContext"], "kept on db error"
            )

    async def test_temporary_pi_fork_is_private_and_never_reopens_parent(self):
        async with self.hosts("pi") as (live, project, profile, worker):
            host = live[-1]
            c, other = Client(host), Client(host)
            source = (await self.result(host, c, "thread/start"))["thread"]["id"]
            await self.start_turn(host, c, source, "first", "parent message")
            await self.idle(host)
            child = (await self.result(host, c, "thread/fork", threadId=source, ephemeral=True))["thread"]
            self.assertTrue(child["ephemeral"])
            key = child["id"]
            self.assertEqual(child["forkedFromId"], source)
            self.assertIsNone(child["parentThreadId"])
            self.assertEqual(len(child["turns"]), 1)
            self.assertIn("error", await self.rpc(host, other, "thread/read", threadId=key))
            self.assertIn("error", await self.rpc(host, other, "turn/start", threadId=key))
            for i in range(2):
                await self.start_turn(host, c, key, str(i), f"private-{i}")
                await self.idle(host)
                self.assertIsNone(self.calls[-1][2])
                self.assertIn("parent message", self.calls[-1][1])
            self.assertIn("private-0", self.calls[-1][1])
            self.assertEqual([source], [x["id"] for x in host.store.list()])
            self.assertNotIn("private-", repr(host.store.turns(source)))
            self.assertEqual(len((await self.result(host, c, "thread/read", threadId=key,
                                                    includeTurns=True))["thread"]["turns"]), 3)
            await self.result(host, c, "thread/unsubscribe", threadId=key)
            self.assertNotIn(key, host.engines)
            self.assertFalse(self.calls[-1][3].exists())
            self.assertIn("error", await self.rpc(host, c, "thread/read", threadId=key))
            self.assertFalse(any(b"private-0" in p.read_bytes() for p in self.gateway.rglob("index.sqlite*")))

    async def test_temporary_active_disconnect_cleans_up(self):
        async with self.hosts("pi") as (live, project, profile, worker):
            host = live[-1]
            c = Client(host)
            key = (await self.result(host, c, "thread/start", ephemeral=True))["thread"]["id"]
            await self.start_turn(host, c, key, "request", "wait-for-interrupt")
            host.disconnect(c)
            await host.temporary.close()
            self.assertFalse(host.active)
            self.assertFalse(host.engines)
            self.assertFalse(host.store.list())

    async def test_usage_survives_resume_and_revert_clears_it(self):
        async with self.hosts("pi") as (live, project, profile, worker):
            host = live[-1]
            c = Client(host)
            key = (await self.result(host, c, "thread/start"))["thread"]["id"]
            async def run(self, prompt, emit, approve):
                for _ in range(2):
                    await emit(dict(type="usage", window=262144, usage=dict(
                        input=17, cacheRead=100, cacheWrite=15, output=12, reasoning=7)))
                await emit(dict(type="text", delta="answer"))
            with patch.object(worker, "run", run):
                turn = await self.start_turn(host, c, key, "one", "question")
                await self.idle(host)
            host.disconnect(c)
            d = Client(host)
            result = await self.result(host, d, "thread/resume", threadId=key, excludeTurns=True)
            self.assertNotIn("_tokenUsage", result["thread"])
            u = next(m["params"] for m in d.messages if m.get("method") == "thread/tokenUsage/updated")
            self.assertEqual(u["turnId"], turn["id"])
            self.assertEqual(u["tokenUsage"]["total"]["totalTokens"], 288)
            self.assertEqual(u["tokenUsage"]["last"]["inputTokens"], 132)
            await self.result(host, d, "thread/revert", threadId=key, beforeTurnId=turn["id"])
            self.assertNotIn("_tokenUsage", host.store.read(key)[0])


if __name__ == "__main__":
    unittest.main()
