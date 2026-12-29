"""Native Antigravity tool cards against a synthetic, loopback-only model."""

import asyncio
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web

from agw import cli_backends, config, engine

if __package__:
    from .test_antigravity_local import GeminiStub
    from .test_relay import AJV, BASE, SCHEMAS
else:
    from test_antigravity_local import GeminiStub
    from test_relay import AJV, BASE, SCHEMAS


class ReadToolStub(GeminiStub):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        if self.calls != 1:
            return await super().generate(request)
        body = await request.json()
        names = {
            d["name"]
            for tool in body.get("tools", [])
            for d in tool.get("functionDeclarations", [])
        }
        if "read_file" not in names:
            raise AssertionError("Native read tool unavailable")
        result = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "read_file",
                                    "args": {
                                        "Path": str(self.path),
                                        "StartLine": 1,
                                        "EndLine": 2,
                                    },
                                }
                            }
                        ],
                    },
                    "finishReason": "STOP",
                    "index": 0,
                }
            ]
        }
        return web.Response(
            text="data: " + json.dumps(result) + "\n\n",
            content_type="text/event-stream",
        )


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("agy"), "macOS and agy required"
)
class AntigravityToolCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_read_card(self):
        with tempfile.TemporaryDirectory(prefix="agw-tool-card-", dir="/tmp") as tmp:
            base = Path(tmp).resolve()
            root = base / "project"
            root.mkdir()
            sample = root / "sample.txt"
            sample.write_text("synthetic first\nsynthetic second\n")
            home = base / "state"
            # Request only a synthetic read through the normal CLI launch.
            # The OS sandbox permits outbound traffic only to the loopback stub.
            stub = ReadToolStub(sample)
            app = web.Application()
            app.router.add_route("*", "/{tail:.*}", stub.generate)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            with (
                patch.object(config, "HOME", home),
                patch.object(engine, "HOME", home),
                patch.dict(os.environ, {"AGW_HOME": str(home)}),
            ):
                profile = config.Profile(
                    "antigravity",
                    "antigravity",
                    "Antigravity",
                    shutil.which("agy"),
                    root,
                    ("",),
                    {},
                )

                def factory(ctx):
                    return cli_backends.create(stub.configure(ctx, port))

                host = engine.Host(
                    SimpleNamespace(limit=2, approval=5, idle=60),
                    profile,
                    "test",
                    {},
                    factory,
                )
                events = []

                async def client(message):
                    events.append(copy.deepcopy(message))

                try:
                    thread = await host.request(
                        client, "thread/start", {"cwd": str(root)}
                    )
                    key = thread["thread"]["id"]
                    await host.request(
                        client,
                        "turn/start",
                        {
                            "threadId": key,
                            "input": [{"type": "text", "text": "Synthetic read"}],
                        },
                    )
                    async with asyncio.timeout(25):
                        while key in host.active:
                            await asyncio.sleep(0.01)
                    self.assertEqual(host.store.turns(key)[-1]["status"], "completed")
                    cards = [
                        e["params"]["item"]
                        for e in events
                        if e.get("method") == "item/completed"
                        and e["params"]["item"].get("type") == "commandExecution"
                    ]
                    self.assertEqual(len(cards), 1)
                    card = cards[0]
                    started = [
                        e["params"]["item"]
                        for e in events
                        if e.get("method") == "item/started"
                        and e["params"]["item"].get("type") == "commandExecution"
                    ]
                    self.assertEqual(len(started), 1)
                    self.assertEqual(started[0]["id"], card["id"])
                    self.assertIn(sample.name, started[0]["command"])
                    self.assertEqual(started[0]["commandActions"][0]["type"], "read")
                    self.assertEqual(card["status"], "completed")
                    self.assertIn("sample.txt", card["command"])
                    self.assertIn("1", card["command"])
                    self.assertIn("2", card["command"])
                    self.assertEqual(card["commandActions"][0]["type"], "read")
                    self.assertEqual(card["commandActions"][0]["path"], sample.name)
                    self.assertEqual(card["commandActions"][0]["name"], sample.name)
                    self.assertIsInstance(card["durationMs"], int)
                    self.assertGreaterEqual(card["durationMs"], 0)
                    self.assertTrue(card["aggregatedOutput"])
                    history = await host.request(
                        client, "thread/read", {"threadId": key, "includeTurns": True}
                    )
                    stored = [
                        item
                        for turn in history["thread"]["turns"]
                        for item in turn["items"]
                        if item.get("id") == card["id"]
                    ]
                    self.assertEqual(stored, [card])
                    cases = [
                        [str(SCHEMAS / "v2" / schema), event["params"]]
                        for event in events
                        for method, schema in (
                            ("item/started", "ItemStartedNotification.json"),
                            ("item/completed", "ItemCompletedNotification.json"),
                        )
                        if event.get("method") == method
                        and event["params"]["item"].get("type") == "commandExecution"
                    ]
                    self.assertEqual(len(cases), 2)
                    validation = await asyncio.to_thread(
                        subprocess.run,
                        ["node", "-e", AJV, str(BASE / "sdk/node_modules/ajv")],
                        input=json.dumps(cases),
                        text=True,
                        capture_output=True,
                        timeout=30,
                        check=True,
                    )
                    self.assertEqual(json.loads(validation.stdout), [])
                    self.assertGreaterEqual(stub.calls, 2)
                    self.assertEqual(
                        sample.read_text(), "synthetic first\nsynthetic second\n"
                    )
                finally:
                    await host.close()
                    await runner.cleanup()
