"""App Server lifecycle matrix over every registered non-echo backend.

The protocol surface and routing are real Host JSON-RPC. Workers are synthetic
so these tests cover shared App Server behavior, not native CLI integrations.
"""

import asyncio
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import catalog, config, engine
from agw.backend import Backend

try:
    from . import mobile_scenario as mobile
except ImportError:
    import mobile_scenario as mobile


BACKENDS = tuple(name for name in catalog.ADAPTERS if name != "echo")


class Client:
    def __init__(self, host):
        self.host = host
        self.messages = []

    async def __call__(self, message):
        self.messages.append(json.loads(json.dumps(message)))


class AgentLifecycle(unittest.IsolatedAsyncioTestCase):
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

    @asynccontextmanager
    async def host(self, kind):
        project = self.base / "projects" / kind
        project.mkdir(parents=True)
        marker = project / "existing.txt"
        marker.write_text("unchanged")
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
        calls = self.calls

        class LifecycleWorker(Backend):
            async def run(self, prompt, emit, approve):
                calls.append((kind, prompt, self.ctx.state))
                if prompt.startswith("wait"):
                    await asyncio.Event().wait()
                if prompt == "fail":
                    raise RuntimeError("synthetic failure")
                if prompt == "with-tool":
                    await emit(
                        {
                            "type": "tool_start",
                            "id": "synthetic-tool",
                            "name": "shell",
                            "parameters": {"command": "synthetic"},
                        }
                    )
                    await emit(
                        {
                            "type": "tool_end",
                            "id": "synthetic-tool",
                            "ok": True,
                            "output": "synthetic tool output",
                        }
                    )
                await emit({"type": "text", "delta": "synthetic response: " + prompt})

        host = engine.Host(
            SimpleNamespace(limit=5, approval=1, idle=60),
            profile,
            "test",
            {},
            LifecycleWorker,
        )
        try:
            yield host, project, profile, LifecycleWorker
        finally:
            await host.close()
            self.assertEqual(marker.read_text(), "unchanged")
            if kind in catalog.READ_ONLY_PROJECTS:
                self.assertEqual(list(project.iterdir()), [marker])

    async def rpc(self, host, client, method, **params):
        self.sequence += 1
        ident = self.sequence
        await host.handle(client, {"id": ident, "method": method, "params": params})
        reply = next(m for m in client.messages if m.get("id") == ident)
        self.assertNotIn("error", reply, f"{method}: {reply.get('error')}")
        return reply["result"]

    async def expect_error(self, host, client, method, **params):
        self.sequence += 1
        ident = self.sequence
        await host.handle(client, {"id": ident, "method": method, "params": params})
        return next(m for m in client.messages if m.get("id") == ident)["error"]

    async def idle(self, host):
        async with asyncio.timeout(3):
            while host.active:
                await asyncio.sleep(0.005)

    async def send(self, host, client, thread, ident, prompt):
        return await self.rpc(
            host, client, "turn/start", **mobile.turn_params(thread, ident, prompt)
        )

    async def test_reconnect_history_paging_items_and_idempotent_replay(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project, profile, worker):
                    client = Client(host)

                    model = await mobile.select_model(partial(self.rpc, host, client))
                    started = await self.rpc(
                        host, client, "thread/start", cwd=str(project), model=model
                    )
                    thread = started["thread"]["id"]
                    first_params = mobile.turn_params(thread, "same-message", "first")
                    first = (
                        await self.rpc(host, client, "turn/start", **first_params)
                    )["turn"]["id"]
                    await self.idle(host)
                    mobile.assert_reply(self, client.messages, thread, first)
                    old_state = host.engines[thread].ctx.state
                    await host.close()
                    replacement = engine.Host(
                        SimpleNamespace(limit=5, approval=1, idle=60),
                        profile,
                        "test",
                        {},
                        worker,
                    )
                    try:
                        reconnect = Client(replacement)
                        replay = await self.rpc(
                            replacement, reconnect, "turn/start", **first_params
                        )
                        self.assertEqual(replay["turn"]["id"], first)
                        self.assertNotIn(thread, replacement.active)
                        resumed = await self.rpc(
                            replacement, reconnect, "thread/resume", threadId=thread
                        )
                        self.assertEqual(
                            [t["id"] for t in resumed["thread"]["turns"]], [first]
                        )
                        second = (
                            await self.send(
                                replacement, reconnect, thread, "second", "second"
                            )
                        )["turn"]["id"]
                        await self.idle(replacement)
                        # Worker state is durable per thread and survives Host
                        # recreation; the new worker owns the same isolated path.
                        self.assertEqual(
                            replacement.engines[thread].ctx.state, old_state
                        )
                        page = await self.rpc(
                            replacement,
                            reconnect,
                            "thread/turns/list",
                            threadId=thread,
                            limit=1,
                        )
                        next_page = await self.rpc(
                            replacement,
                            reconnect,
                            "thread/turns/list",
                            threadId=thread,
                            limit=1,
                            cursor=page["nextCursor"],
                        )
                        self.assertEqual(
                            {page["data"][0]["id"], next_page["data"][0]["id"]},
                            {first, second},
                        )
                        items = (
                            await self.rpc(
                                replacement,
                                reconnect,
                                "thread/items/list",
                                threadId=thread,
                                turnId=second,
                            )
                        )["data"]
                        self.assertTrue(items)
                        read = await self.rpc(
                            replacement,
                            reconnect,
                            "thread/items/read",
                            threadId=thread,
                            turnId=second,
                            itemIds=[items[-1]["item"]["id"]],
                        )
                        self.assertEqual(
                            [r["item"]["id"] for r in read["data"]],
                            [items[-1]["item"]["id"]],
                        )
                        earlier_items = await self.rpc(
                            replacement,
                            reconnect,
                            "thread/items/list",
                            threadId=thread,
                            turnId=first,
                        )
                        outside_id = earlier_items["data"][-1]["item"]["id"]
                        scoped = await self.rpc(
                            replacement,
                            reconnect,
                            "thread/items/read",
                            threadId=thread,
                            turnId=second,
                            itemIds=[outside_id],
                        )
                        self.assertEqual(scoped["data"], [])
                        for bad in (
                            {"threadId": thread, "itemIds": [outside_id]},
                            {"threadId": thread, "turnId": second},
                            {
                                "threadId": thread,
                                "turnId": second,
                                "itemIds": "not-an-array",
                            },
                            {"threadId": thread, "turnId": second, "itemIds": []},
                            {
                                "threadId": thread,
                                "turnId": second,
                                "itemIds": ["x"] * 101,
                            },
                        ):
                            error = await self.expect_error(
                                replacement, reconnect, "thread/items/read", **bad
                            )
                            self.assertEqual(error["code"], -32602, bad)
                        self.assertEqual(
                            sum(c[0] == kind and c[1] == "first" for c in self.calls), 1
                        )
                    finally:
                        await replacement.close()

    async def test_resume_initial_history_page_and_item_views(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project, _profile, _worker):
                    client = Client(host)
                    thread = (
                        await self.rpc(host, client, "thread/start", cwd=str(project))
                    )["thread"]["id"]
                    for n in range(2):
                        await self.send(
                            host,
                            client,
                            thread,
                            f"message-{n}",
                            "with-tool" if n == 1 else f"prompt-{n}",
                        )
                        await self.idle(host)
                    before = json.dumps(host.store.turns(thread), sort_keys=True)
                    resumed = await self.rpc(
                        host,
                        client,
                        "thread/resume",
                        threadId=thread,
                        excludeTurns=True,
                        initialTurnsPage={"limit": 1, "itemsView": "summary"},
                    )
                    self.assertEqual(resumed["thread"]["turns"], [])
                    first_page = resumed["initialTurnsPage"]
                    self.assertEqual(len(first_page["data"]), 1)
                    self.assertEqual(first_page["data"][0]["itemsView"], "summary")
                    self.assertGreaterEqual(len(first_page["data"][0]["items"]), 1)
                    self.assertEqual(
                        [item["type"] for item in first_page["data"][0]["items"]],
                        ["userMessage", "agentMessage"],
                    )
                    followup = await self.rpc(
                        host,
                        client,
                        "thread/turns/list",
                        threadId=thread,
                        limit=1,
                        cursor=first_page["nextCursor"],
                        itemsView="full",
                    )
                    self.assertEqual(followup["data"][0]["itemsView"], "full")
                    self.assertEqual(len(followup["data"][0]["items"]), 2)
                    self.assertNotEqual(
                        first_page["data"][0]["id"], followup["data"][0]["id"]
                    )
                    null_defaults = await self.rpc(
                        host,
                        client,
                        "thread/turns/list",
                        threadId=thread,
                        limit=1,
                        sortDirection=None,
                        itemsView=None,
                    )
                    self.assertEqual(null_defaults["data"][0]["itemsView"], "full")
                    self.assertEqual(
                        null_defaults["data"][0]["id"], first_page["data"][0]["id"]
                    )
                    not_loaded = await self.rpc(
                        host,
                        client,
                        "thread/turns/list",
                        threadId=thread,
                        limit=1,
                        itemsView="notLoaded",
                    )
                    self.assertEqual(not_loaded["data"][0]["items"], [])
                    self.assertEqual(not_loaded["data"][0]["metadata"], None)
                    full = await self.rpc(
                        host, client, "thread/resume", threadId=thread
                    )
                    self.assertEqual(len(full["thread"]["turns"]), 2)
                    self.assertEqual(
                        json.dumps(host.store.turns(thread), sort_keys=True), before
                    )

                    replacement = Client(host)
                    meta_before = host.store.read(thread)[0]
                    for invalid_page in (
                        {"limit": 1, "sortDirection": "sideways"},
                        {"limit": 1, "itemsView": "compact"},
                        {"limit": 1, "cursor": "not-an-initial-page-field"},
                    ):
                        error = await self.expect_error(
                            host,
                            replacement,
                            "thread/resume",
                            threadId=thread,
                            excludeTurns=True,
                            initialTurnsPage=invalid_page,
                        )
                        self.assertEqual(error["code"], -32602)
                        self.assertNotIn(replacement, host.listeners.get(thread, set()))
                        self.assertEqual(host.store.read(thread)[0], meta_before)
                    empty_thread = (
                        await self.rpc(host, client, "thread/start", cwd=str(project))
                    )["thread"]["id"]
                    for invalid in (
                        {"itemsView": "compact"},
                        {"sortDirection": "sideways"},
                    ):
                        error = await self.expect_error(
                            host,
                            client,
                            "thread/turns/list",
                            threadId=empty_thread,
                            **invalid,
                        )
                        self.assertEqual(error["code"], -32602)

    async def test_queue_interrupt_failure_recovery_and_unsupported_steer(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project, _profile, _worker):
                    client = Client(host)
                    started = await self.rpc(
                        host, client, "thread/start", cwd=str(project)
                    )
                    thread = started["thread"]["id"]
                    active = (await self.send(host, client, thread, "waiting", "wait"))[
                        "turn"
                    ]
                    await self.rpc(
                        host,
                        client,
                        "thread/queue/add",
                        threadId=thread,
                        clientUserMessageId="queued",
                        input=[{"type": "text", "text": "from queue"}],
                    )
                    queue = await self.rpc(
                        host, client, "thread/queue/list", threadId=thread, limit=1
                    )
                    self.assertEqual(queue["data"][0]["clientUserMessageId"], "queued")
                    error = await self.expect_error(
                        host,
                        client,
                        "turn/steer",
                        threadId=thread,
                        turnId=active["id"],
                        input=[{"type": "text", "text": "unsupported"}],
                    )
                    self.assertEqual(error["code"], -32602)
                    self.assertIn("steer", error["message"].lower())
                    await self.rpc(
                        host,
                        client,
                        "turn/interrupt",
                        threadId=thread,
                        turnId=active["id"],
                    )
                    await self.idle(host)
                    self.assertEqual(
                        host.store.turns(thread)[-1]["status"], "interrupted"
                    )
                    queued_turn = (
                        await self.rpc(
                            host, client, "thread/queue/start", threadId=thread
                        )
                    )["turn"]
                    await self.idle(host)
                    self.assertEqual(queued_turn["status"], "inProgress")
                    self.assertEqual(
                        host.store.turns(thread)[-1]["status"], "completed"
                    )
                    await self.send(host, client, thread, "will-fail", "fail")
                    await self.idle(host)
                    self.assertFalse(host.active)
                    self.assertEqual(host.store.turns(thread)[-1]["status"], "failed")
                    recovered = (
                        await self.send(
                            host, client, thread, "recovery", "after failure"
                        )
                    )["turn"]
                    await self.idle(host)
                    self.assertEqual(
                        host.store.turns(thread)[-1]["id"], recovered["id"]
                    )
                    self.assertEqual(
                        host.store.turns(thread)[-1]["status"], "completed"
                    )


if __name__ == "__main__":
    unittest.main()
