"""Isolated admission limits across real gateway hosts and synthetic workers."""

import asyncio
from collections import defaultdict
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from agw import config, engine, service
from agw.backend import Backend


class FakeTransport:
    reader = None

    async def call(self, op, key, **kwargs):
        return {"accountKey": "a" * 20, "status": "connected"}


class ControlledBackend(Backend):
    gates = None
    started = None

    async def run(self, prompt, emit, approve):
        self.started[prompt].set()
        await self.gates[prompt].wait()
        if prompt == "fail":
            raise RuntimeError("synthetic failure")
        await emit({"type": "text", "delta": "synthetic answer"})


class Client:
    async def __call__(self, message):
        pass


class ConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "gateway"
        self.home.mkdir()
        project = self.base / "project"
        project.mkdir()
        self.enterContext(patch.dict(os.environ, AGW_HOME=str(self.home)))
        for module in (config, engine, service):
            self.enterContext(patch.object(module, "HOME", self.home))
        self.path = self.home / "config.toml"
        self.text = (
            f"root = {json.dumps(str(project))}\n"
            "enabled = []\n"
            "max_active = 5\n"
            "max_active_global = 30\n"
            + "".join(f'\n[agents.host{i}]\nbackend = "echo"\n' for i in range(8))
        )
        self.path.write_text(self.text)
        self.cfg = config.Config(self.path)
        self.svc = service.Service(self.cfg)
        self.svc.transport = FakeTransport()
        self.client = Client()
        self.gates = defaultdict(asyncio.Event)
        self.started = defaultdict(asyncio.Event)
        self.addCleanup(setattr, ControlledBackend, "gates", None)
        self.addCleanup(setattr, ControlledBackend, "started", None)
        ControlledBackend.gates = self.gates
        ControlledBackend.started = self.started
        self.addAsyncCleanup(self.close_hosts)
        for key in self.cfg.profiles:
            await self.svc.enable(key)
            self.svc.hosts[key].factory = ControlledBackend

    async def close_hosts(self):
        for key in list(self.svc.hosts):
            await self.svc.disable(key)

    async def ask(self, host, method, **params):
        return await self.svc.hosts[host].request(self.client, method, params)

    async def thread(self, host):
        return (await self.ask(host, "thread/start"))["thread"]["id"]

    async def start(self, host, thread, prompt, client=None):
        return (await self.ask(
            host, "turn/start", threadId=thread,
            clientUserMessageId=client or prompt,
            input=[{"type": "text", "text": prompt}],
        ))["turn"]

    async def finish(self, host, thread, prompt):
        work = self.svc.hosts[host].active[thread]
        self.gates[prompt].set()
        await asyncio.wait_for(asyncio.shield(work.task), 3)

    async def test_host_and_global_limits_and_duplicate(self):
        threads = {}
        for i in range(6):
            host = f"host{i}"
            threads[host] = []
            for j in range(5):
                thread = await self.thread(host)
                prompt = f"{host}-{j}"
                turn = await self.start(host, thread, prompt)
                threads[host].append(thread)
                if i == j == 0:
                    duplicate = await self.start(host, thread, prompt)
                    self.assertEqual(duplicate["id"], turn["id"])
                    with self.assertRaises(ValueError):
                        await self.start(host, thread, "same-thread-new")
            if i == 0:
                sixth = await self.thread(host)
                with self.assertRaises(ValueError):
                    await self.start(host, sixth, "sixth")
        status = self.svc.status()["concurrency"]
        self.assertEqual(status, {
            "active": 30, "maxActivePerHost": 5, "maxActiveGlobal": 30,
        })
        spare = await self.thread("host6")
        with self.assertRaises(ValueError):
            await self.start("host6", spare, "thirty-first")
        await self.finish("host0", threads["host0"][0], "host0-0")
        await self.start("host6", spare, "thirty-first")
        self.assertEqual(self.svc.status()["concurrency"]["active"], 30)

    async def test_queue_preserved_when_rejected_and_capacity_released(self):
        host = "host0"
        threads = [await self.thread(host) for _ in range(6)]
        for i, thread in enumerate(threads[:5]):
            await self.start(host, thread, f"busy-{i}")
        queued = await self.ask(
            host, "thread/queue/add", threadId=threads[5],
            clientUserMessageId="queued",
            input=[{"type": "text", "text": "queued"}],
        )
        with self.assertRaises(ValueError):
            await self.ask(host, "thread/queue/start", threadId=threads[5])
        page = await self.ask(host, "thread/queue/list", threadId=threads[5])
        self.assertEqual(page["data"][0]["id"], queued["queuedSubmission"]["id"])
        active = self.svc.hosts[host].active[threads[0]]
        await self.ask(host, "turn/interrupt", threadId=threads[0], turnId=active.turn["id"])
        self.assertEqual(len(self.svc.hosts[host].active), 4)
        await self.ask(host, "thread/queue/start", threadId=threads[5])
        await self.finish(host, threads[5], "queued")
        self.assertEqual(len(self.svc.hosts[host].active), 4)
        failed = await self.thread("host1")
        await self.start("host1", failed, "fail")
        await self.finish("host1", failed, "fail")
        self.assertFalse(self.svc.hosts["host1"].active)
        draining = await self.thread(host)
        await self.start(host, draining, "draining")
        await asyncio.wait_for(self.started["draining"].wait(), 3)
        await self.svc.disable(host)
        self.assertEqual(self.svc.status()["concurrency"]["active"], 0)
        await self.svc.enable(host)
        self.assertEqual(self.svc.status()["concurrency"]["active"], 0)

    async def test_custom_limits(self):
        self.path.write_text(self.text.replace("max_active = 5", "max_active = 2")
                             .replace("max_active_global = 30", "max_active_global = 3"))
        cfg = config.Config(self.path)
        self.assertEqual((cfg.limit, cfg.global_limit), (2, 3))
        await self.close_hosts()
        self.svc = service.Service(cfg)
        self.svc.transport = FakeTransport()
        for key in cfg.profiles:
            await self.svc.enable(key)
            self.svc.hosts[key].factory = ControlledBackend
        for host, prompts in (("host0", ("a", "b")), ("host1", ("c",))):
            for prompt in prompts:
                await self.start(host, await self.thread(host), prompt)
        for host in ("host0", "host2"):
            with self.assertRaises(ValueError):
                await self.start(host, await self.thread(host), "rejected")
        self.assertEqual(self.svc.status()["concurrency"]["active"], 3)

    async def test_draining_host_keeps_global_capacity_until_closed(self):
        for i in range(6):
            host = f"host{i}"
            for j in range(5):
                await self.start(host, await self.thread(host), f"drain-{i}-{j}")
        spare = await self.thread("host6")
        host = self.svc.hosts["host0"]
        original_close = host.close
        closing, release = asyncio.Event(), asyncio.Event()

        async def slow_close():
            closing.set()
            await release.wait()
            await original_close()

        host.close = slow_close
        task = asyncio.create_task(self.svc.disable("host0"))
        try:
            await asyncio.wait_for(closing.wait(), 3)
            self.assertEqual(self.svc.status()["concurrency"]["active"], 30)
            with self.assertRaises(ValueError):
                await self.start("host6", spare, "after-drain")
        finally:
            release.set()
            await task
        self.assertEqual(self.svc.status()["concurrency"]["active"], 25)
        await self.start("host6", spare, "after-drain")
        self.assertEqual(self.svc.status()["concurrency"]["active"], 26)

    async def test_multiple_clients_do_not_duplicate_or_consume_capacity(self):
        host = "host0"
        thread = await self.thread(host)
        turn = await self.start(host, thread, "shared")
        second = Client()
        await self.svc.hosts[host].request(second, "thread/resume", {"threadId": thread})
        params = {
            "threadId": thread,
            "clientUserMessageId": "shared",
            "input": [{"type": "text", "text": "shared"}],
        }
        replay = await self.svc.hosts[host].request(second, "turn/start", params)
        self.assertEqual(replay["turn"]["id"], turn["id"])
        params["clientUserMessageId"] = "different"
        with self.assertRaises(ValueError):
            await self.svc.hosts[host].request(second, "turn/start", params)
        self.assertEqual(self.svc.status()["concurrency"]["active"], 1)
        await self.finish(host, thread, "shared")
        self.assertEqual(self.svc.status()["concurrency"]["active"], 0)

    def test_template_defaults(self):
        template = tomllib.loads((config.BASE / "config.example.toml").read_text())
        self.assertEqual(template["max_active"], 5)
        self.assertEqual(template["max_active_global"], 30)
        self.path.write_text(self.text.replace("max_active = 5\n", "")
                             .replace("max_active_global = 30\n", ""))
        defaults = config.Config(self.path)
        self.assertEqual((defaults.limit, defaults.global_limit), (5, 30))
