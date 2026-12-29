"""Mobile protocol matrix using a synthetic worker for every native backend.

These checks exercise gateway routing and persistence, not provider login or models.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine, catalog
from agw.backend import Backend

try:
    from . import mobile_scenario as mobile
except ImportError:
    import mobile_scenario as mobile


BACKENDS = tuple(name for name in catalog.ADAPTERS if name != "echo")
READ_ONLY = catalog.READ_ONLY_PROJECTS
PROTOCOL_INVENTORY = json.loads(
    (Path(__file__).with_name("protocol_inventory.json")).read_text()
)


class Client:
    def __init__(self, host, decision="accept"):
        self.host = host
        self.decision = decision
        self.messages = []

    async def __call__(self, message):
        self.messages.append(json.loads(json.dumps(message)))
        if message.get("method") == "item/commandExecution/requestApproval":
            await self.host.handle(
                self, {"id": message["id"], "result": {"decision": self.decision}}
            )


class MobileBackends(unittest.IsolatedAsyncioTestCase):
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
        self.calls = []
        self.decisions = []
        self.seq = 0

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
        calls, decisions = self.calls, self.decisions

        class MockWorker(Backend):
            async def run(self, prompt, emit, approve):
                calls.append((kind, self.ctx.model, self.ctx.cwd, self.ctx.state))
                decisions.append(
                    (kind, await approve({"command": "synthetic command"}))
                )
                await emit({"type": "text", "delta": "synthetic response"})

        host = engine.Host(
            SimpleNamespace(limit=5, approval=1, idle=60),
            profile,
            "test",
            {},
            MockWorker,
        )
        try:
            yield host, project
        finally:
            await host.close()
            self.assertEqual(marker.read_text(), "unchanged")
            if kind in READ_ONLY:
                self.assertEqual(list(project.iterdir()), [marker])
                self.assertFalse((self.home / "Documents" / "Codex").exists())

    async def rpc(self, host, client, method, **params):
        self.seq += 1
        ident = self.seq
        await host.handle(client, {"id": ident, "method": method, "params": params})
        reply = next(m for m in client.messages if m.get("id") == ident)
        self.assertNotIn("error", reply, f"{method}: {reply.get('error')}")
        return reply["result"]

    async def idle(self, host):
        async with asyncio.timeout(3):
            while host.active:
                await asyncio.sleep(0.005)

    def bound_rpc(self, host, client):
        async def call(method, **params):
            return await self.rpc(host, client, method, **params)

        return call

    async def test_picker_and_explicit_project(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project):
                    client = Client(host)
                    model = await mobile.select_model(self.bound_rpc(host, client))
                    started = await self.rpc(
                        host, client, "thread/start", cwd=str(project), model=model
                    )
                    self.assertEqual(Path(started["thread"]["cwd"]), project)
                    key = started["thread"]["id"]
                    turn = await self.rpc(
                        host,
                        client,
                        "turn/start",
                        **mobile.turn_params(key, "project", "synthetic"),
                    )
                    await self.idle(host)
                    mobile.assert_reply(self, client.messages, key, turn["turn"]["id"])
                    self.assertEqual(host.store.turns(key)[-1]["status"], "completed")
                    self.assertIn((kind, True), self.decisions)

    async def test_projectless_first_send_reconnect_and_isolation(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project):
                    client = Client(host)
                    rpc = self.bound_rpc(host, client)
                    model = await mobile.select_model(rpc)
                    leaf = await mobile.prepare_directory(rpc, self.home)
                    self.seq += 1
                    duplicate = Client(host)
                    await host.handle(
                        duplicate,
                        {
                            "id": self.seq,
                            "method": "fs/createDirectory",
                            "params": {"path": str(leaf), "recursive": False},
                        },
                    )
                    self.assertIn(
                        "error",
                        next(m for m in duplicate.messages if m.get("id") == self.seq),
                    )
                    started = await self.rpc(
                        host, client, "thread/start", cwd=str(leaf), model=model
                    )
                    key = started["thread"]["id"]
                    params = mobile.turn_params(key, "first", "synthetic")
                    first = (await self.rpc(host, client, "turn/start", **params))[
                        "turn"
                    ]["id"]
                    await self.idle(host)
                    mobile.assert_reply(self, client.messages, key, first)
                    self.assertTrue(
                        any(
                            m.get("method") == "turn/completed" for m in client.messages
                        )
                    )
                    host.disconnect(client)
                    replacement = Client(host, decision="decline")
                    replay = await self.rpc(host, replacement, "turn/start", **params)
                    self.assertEqual(replay["turn"]["id"], first)
                    resumed = await self.rpc(
                        host, replacement, "thread/resume", threadId=key
                    )
                    self.assertEqual(resumed["thread"]["turns"][0]["id"], first)
                    self.assertEqual(resumed["approvalPolicy"], "on-request")
                    self.assertEqual(resumed["sandbox"]["type"], "externalSandbox")
                    second = await self.rpc(
                        host,
                        replacement,
                        "turn/start",
                        **mobile.turn_params(key, "second", "synthetic", "on-failure"),
                    )
                    await self.idle(host)
                    mobile.assert_reply(
                        self, replacement.messages, key, second["turn"]["id"]
                    )
                    self.assertEqual(len(host.store.turns(key)), 2)
                    calls = [c for c in self.calls if c[0] == kind]
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(
                        [
                            decision
                            for backend, decision in self.decisions
                            if backend == kind
                        ],
                        [True, False],
                    )
                    if kind in READ_ONLY:
                        self.assertNotEqual(calls[0][2], project)
                        self.assertTrue(calls[0][2].is_relative_to(self.gateway))
        states = [
            next((c[3] for c in self.calls if c[0] == kind), None) for kind in BACKENDS
        ]
        self.assertNotIn(None, states)
        self.assertEqual(len(states), len(set(states)))

    async def test_read_only_project_rejects_directory_creation(self):
        for kind in sorted(READ_ONLY):
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project):
                    client = Client(host)
                    for path in (
                        project / "unrequested",
                        project / "Documents" / "Codex-other",
                        project / "Documents" / "Codex" / ".." / "unrequested",
                        project / "Documents" / "Codex" / ".ssh" / "unrequested",
                    ):
                        self.seq += 1
                        await host.handle(
                            client,
                            {
                                "id": self.seq,
                                "method": "fs/createDirectory",
                                "params": {"path": str(path), "recursive": True},
                            },
                        )
                        reply = next(
                            m for m in client.messages if m.get("id") == self.seq
                        )
                        self.assertIn("error", reply)
                        self.assertFalse(path.exists())

    async def test_readonly_virtual_home_alias_uses_private_workspace(self):
        for kind in sorted(READ_ONLY):
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project):
                    client = Client(host)
                    rpc = self.bound_rpc(host, client)
                    home = (await rpc("command/exec", command=["echo", "$HOME"]))[
                        "stdout"
                    ].strip()
                    self.assertEqual(Path(home), project)
                    root = Path(home) / "Documents" / "Codex"
                    day = root / "2026-12-20"
                    leaf = day / "synthetic"
                    for path in (root, day, leaf):
                        await rpc("fs/createDirectory", path=str(path), recursive=False)
                        self.assertTrue(
                            (await rpc("fs/getMetadata", path=str(path)))["isDirectory"]
                        )
                        self.assertFalse(path.exists())
                    with self.assertRaises(FileExistsError):
                        await host.request(
                            client,
                            "fs/createDirectory",
                            {"path": str(leaf), "recursive": False},
                        )
                    other = await rpc(
                        "fs/createUniqueDirectory",
                        path=str(leaf),
                        resolveSymlinksThrough=str(project),
                    )
                    self.assertTrue(other["path"].endswith("synthetic-2"))
                    started = await rpc("thread/start", cwd=str(leaf))
                    key = started["thread"]["id"]
                    self.assertNotIn(str(self.gateway), started["cwd"])
                    self.assertEqual(
                        (await rpc("thread/resume", threadId=key, cwd=str(leaf)))[
                            "cwd"
                        ],
                        started["cwd"],
                    )
                    self.assertEqual(
                        (await rpc("thread/list", cwd=str(leaf)))["data"][0]["id"], key
                    )
                    await rpc(
                        "turn/start", **mobile.turn_params(key, "first", "synthetic")
                    )
                    await self.idle(host)
                    self.assertEqual(host.store.turns(key)[-1]["status"], "completed")
                    self.assertTrue(self.calls[-1][2].is_relative_to(self.gateway))
                    self.assertFalse((project / "Documents").exists())

    async def test_mobile_policy_hints_never_approve_tools(self):
        for kind in BACKENDS:
            with self.subTest(backend=kind):
                async with self.host(kind) as (host, project):
                    accept = Client(host)
                    decline = Client(host, decision="decline")
                    started = await self.rpc(
                        host, accept, "thread/start", cwd=str(project)
                    )
                    key = started["thread"]["id"]
                    await self.rpc(
                        host,
                        accept,
                        "turn/start",
                        **mobile.turn_params(key, "one", "synthetic"),
                    )
                    await self.idle(host)
                    await self.rpc(
                        host,
                        decline,
                        "turn/start",
                        **mobile.turn_params(key, "two", "synthetic", "on-failure"),
                    )
                    await self.idle(host)
                    resumed = await self.rpc(
                        host, decline, "thread/resume", threadId=key
                    )
                    self.assertEqual(resumed["approvalPolicy"], "on-request")
                    self.assertEqual(resumed["sandbox"]["type"], "externalSandbox")
                    self.assertEqual(
                        [
                            decision
                            for backend, decision in self.decisions
                            if backend == kind
                        ],
                        [True, False],
                    )
                    for client in (accept, decline):
                        approval = [
                            message for message in client.messages
                            if message.get("method") == "item/commandExecution/requestApproval"
                        ]
                        self.assertEqual(len(approval), 1, kind)
                        request = approval[0]
                        self.assertEqual(
                            set(request["params"]) & {
                                "itemId", "startedAtMs", "threadId", "turnId"
                            },
                            {"itemId", "startedAtMs", "threadId", "turnId"},
                            kind,
                        )
                        self.assertIsInstance(request["params"]["startedAtMs"], int, kind)
                        contract = PROTOCOL_INVENTORY["approval_request_contracts"][
                            "item/commandExecution/requestApproval"
                        ]
                        self.assertTrue(
                            set(contract["required_envelope"]) <= set(request), kind
                        )
                        self.assertTrue(
                            set(contract["params_required"]) <= set(request["params"]), kind
                        )
                        resolved = [
                            message for message in client.messages
                            if message.get("method") == "serverRequest/resolved"
                        ]
                        self.assertEqual(len(resolved), 2 if client is accept else 1, kind)
                        matching = [
                            message for message in resolved
                            if message["params"].get("requestId") == request["id"]
                        ]
                        self.assertEqual(len(matching), 1, kind)
                        for message in client.messages:
                            method = message.get("method")
                            contract = PROTOCOL_INVENTORY["emitted_notification_contracts"].get(method)
                            if contract:
                                self.assertTrue(
                                    set(contract["params_required"]) <= set(message.get("params", {})),
                                    f"{kind}: {method}",
                                )
