"""Native protocol handshakes using isolated local state and no external network."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from agw.config import Profile, mkdir
from agw.native import Kimi


@unittest.skipUnless(sys.platform == "darwin", "macOS sandbox required")
class Handshakes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agw-handshake-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        import agw.config as config

        for p in (
            patch.object(config, "HOME", self.base / "gateway"),
            patch.dict(os.environ, {"AGW_HOME": str(self.base / "gateway")}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def context(self, key):
        command = shutil.which(key)
        if not command:
            self.skipTest(key + " unavailable")
        state = mkdir(self.base / "gateway" / "workers" / key / "threads" / "test")
        profile = Profile(key, key, key, command, self.root, ("",), {})
        ctx = profile.context(
            {"cwd": str(self.root), "model": key + "/default"}, state, None
        )
        ctx.prefix = (
            *ctx.prefix[:2],
            ctx.prefix[2]
            + '\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:*"))',
        )
        return ctx

    async def test_pi_get_state(self):
        ctx = self.context("pi")
        proc = await asyncio.create_subprocess_exec(
            *ctx.argv(ctx.command, "--mode", "rpc", "--no-session"),
            cwd=ctx.cwd,
            env=ctx.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            proc.stdin.write(b'{"id":"check","type":"get_state"}\n')
            await proc.stdin.drain()
            async with asyncio.timeout(20):
                while True:
                    line = await proc.stdout.readline()
                    self.assertTrue(line, "Pi RPC ended before response")
                    msg = json.loads(line)
                    if msg.get("id") == "check":
                        self.assertTrue(msg.get("success"))
                        self.assertEqual(msg.get("command"), "get_state")
                        break
        finally:
            if proc.returncode is None:
                import signal
                import contextlib

                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    await proc.wait()

    async def test_kimi_hello_subscribe(self):
        backend = Kimi(self.context("kimi"))
        try:
            await backend.start()
            session = await backend.request(
                "POST", "/sessions", json={"metadata": {"cwd": str(self.root)}}
            )
            sid = session.get("data", session)["id"]
            async with backend.http.ws_connect(backend.base + "/ws") as ws:
                async with asyncio.timeout(10):
                    self.assertEqual((await ws.receive_json())["type"], "server_hello")
                    for kind, payload in (
                        ("client_hello", {"client_id": uuid.uuid4().hex}),
                        ("subscribe", {"session_ids": [sid]}),
                    ):
                        ident = uuid.uuid4().hex
                        await ws.send_json(
                            {"type": kind, "id": ident, "payload": payload}
                        )
                        while True:
                            msg = await ws.receive_json()
                            if msg.get("type") == "ack" and msg.get("id") == ident:
                                self.assertEqual(msg.get("code"), 0)
                                if kind == "subscribe":
                                    self.assertIn(sid, msg["payload"]["accepted"])
                                break
        finally:
            await backend.close()
