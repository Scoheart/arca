"""Restricted host command checks over a synthetic Host instance."""

import asyncio
import base64
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import config, engine
from agw.backend import Backend
from agw.service import Connection
from agw.locations import Locations


class Client:
    def __init__(self):
        self.messages = []

    async def __call__(self, value):
        self.messages.append(json.loads(json.dumps(value)))


class HostOpsTests(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_architecture_probe_is_fixed_and_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            host = SimpleNamespace(profile=SimpleNamespace(root=root, kind="synthetic"))
            host.workspace = Locations(host.profile, root / "scratch")
            params = dict(command=["/usr/bin/uname", "-m"], cwd=str(root), timeoutMs=10000,
                          outputBytesCap=256, streamStdin=True, streamStdoutStderr=True)
            self.assertEqual(engine.host_ops._desktop_probe(host, params), (params["command"], str(root)))
            for changed in [dict(command=["/usr/bin/uname", "-a"]), dict(tty=True), dict(cwd="/")]:
                self.assertIsNone(engine.host_ops._desktop_probe(host, dict(params, **changed)))

    async def test_desktop_git_location_probes_match_an_ordinary_checkout(self):
        class Host:
            pass
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "project"
            root.mkdir()
            repo = root / "sample repo"
            cwd = repo / "one" / "two"
            cwd.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            host = Host()
            host.profile = SimpleNamespace(root=root, kind="synthetic")
            host.workspace = Locations(host.profile, base / "scratch")
            prefix = ["git", "-c", "safe.bareRepository=explicit", "-c",
                      "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", "rev-parse"]
            params = dict(processHandle="probe", cwd=str(cwd), streamStdin=True,
                          streamStdoutStderr=True, timeoutMs=59000,
                          env={"LC_MESSAGES": "C", "LANGUAGE": "C", "GIT_TERMINAL_PROMPT": "0",
                               "GIT_OPTIONAL_LOCKS": "0"})
            for tail in (["--show-toplevel"], ["--absolute-git-dir"], ["--show-prefix"],
                         ["--path-format=absolute", "--show-toplevel", "--git-common-dir"]):
                client = Client()
                expected = subprocess.check_output(["git", "rev-parse", *tail], cwd=cwd)
                with patch.object(asyncio, "create_subprocess_exec", side_effect=AssertionError):
                    entry = await engine.host_ops._spawn(host, client, dict(params, command=prefix+tail))
                    await entry["task"]
                self.assertEqual([m["method"] for m in client.messages],
                                 ["process/outputDelta", "process/exited"])
                self.assertEqual(base64.b64decode(client.messages[0]["params"]["deltaBase64"]), expected)
                self.assertEqual(client.messages[-1]["params"]["stdout"], "")
                self.assertEqual(client.messages[-1]["params"]["exitCode"], 0)
            valid = dict(params, command=prefix+["--show-toplevel"])
            result = await engine.host_ops._exec(host, Client(), dict(
                valid, cwd=str(root), streamStdin=False, streamStdoutStderr=False))
            self.assertEqual(result["exitCode"], 128)
            self.assertNotIn(str(base), result["stderr"])
            link = root / "link"
            link.symlink_to(repo, target_is_directory=True)
            for changed in (dict(env={"GIT_DIR": str(base)}), dict(command=prefix+["--verify","HEAD"]),
                            dict(cwd=str(base)), dict(cwd=str(link)), dict(tty=True),
                            dict(command=prefix[:3]+["status"]), dict(command=prefix+["--git-path","config"])):
                with self.assertRaises((ValueError, OSError)):
                    await engine.host_ops._spawn(host, Client(), dict(valid, **changed))
            (root / ".git").write_text("gitdir: /untrusted")
            with self.assertRaises((ValueError, OSError)):
                await engine.host_ops._spawn(host, Client(), dict(valid, cwd=str(root)))

    async def test_pipe_exit_is_single_and_handle_is_reusable_after_timeout(self):
        class Host:
            profile = SimpleNamespace(root=Path.cwd())
        host, client = Host(), Client()
        ops = engine.host_ops
        params = dict(processHandle="probe", command=["cat"], streamStdin=True,
                      streamStdoutStderr=True, timeoutMs=60)
        entry = await ops._spawn(host, client, params)
        await asyncio.wait_for(entry["task"], 2)
        self.assertEqual([m["method"] for m in client.messages], ["process/exited"])
        self.assertNotEqual(client.messages[0]["params"]["exitCode"], 0)
        self.assertFalse(ops._state(host).processes)
        for stream in (True, False):
            client.messages.clear()
            entry = await ops._spawn(host, client, dict(
                params, command=["echo", "hello"], streamStdin=False, timeoutMs=1000,
                streamStdoutStderr=stream, outputBytesCap=3))
            await asyncio.wait_for(entry["task"], 2)
            self.assertEqual(client.messages[-1]["method"], "process/exited")
            result = client.messages[-1]["params"]
            self.assertEqual(result["stdout"], "" if stream else "hel")
            self.assertTrue(result["stdoutCapReached"])
            self.assertEqual(len(client.messages), 2 if stream else 1)
            if stream:
                delta = client.messages[0]["params"]
                self.assertEqual(base64.b64decode(delta["deltaBase64"]), b"hel")
                self.assertTrue(delta["capReached"])

    async def test_process_streams_have_independent_caps(self):
        class Host:
            profile = SimpleNamespace(root=Path.cwd())
        host, client = Host(), Client()
        ops = engine.host_ops
        # Synthetic executable only. Do not add a shell to the host vocabulary.
        with patch.object(ops, "_command", return_value=(
                ["/bin/sh", "-c", "printf abcd; printf wxyz >&2"], str(Path.cwd()))):
            entry = await ops._spawn(host, client, dict(
                processHandle="caps", command=["test"], outputBytesCap=3))
            await asyncio.wait_for(entry["task"], 2)
        result = client.messages[-1]["params"]
        self.assertEqual((result["stdout"], result["stderr"]), ("abc", "wxy"))
        self.assertTrue(result["stdoutCapReached"] and result["stderrCapReached"])

    async def test_safe_command_and_process_lifecycle_are_connection_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            project = base / "project"
            project.mkdir()
            (project / "visible.txt").write_text("ok")
            profile = config.Profile(
                "synthetic", "Synthetic", "synthetic", "/unused", project, ("",), {}
            )
            cfg = SimpleNamespace(limit=2, global_limit=4, approval=1, idle=60)
            with (
                patch.object(config, "HOME", base / "state"),
                patch.object(engine, "HOME", base / "state"),
            ):
                host = engine.Host(cfg, profile, "test", {}, Backend)
                one, two = Client(), Client()
                try:
                    reply = await host.request(
                        one, "command/exec", {"command": ["echo", "safe", "text"]}
                    )
                    self.assertEqual(reply["exitCode"], 0)
                    self.assertEqual(reply["stdout"], "safe text\n")
                    streamed = await host.request(
                        one,
                        "command/exec",
                        {
                            "processId": "streamed",
                            "command": ["echo", "streamed text"],
                            "streamStdoutStderr": True,
                        },
                    )
                    self.assertEqual(streamed["stdout"], "")
                    self.assertTrue(
                        any(
                            message.get("method") == "command/exec/outputDelta"
                            and message.get("params", {}).get("processId") == "streamed"
                            for message in one.messages
                        )
                    )
                    self.assertFalse(
                        any(
                            message.get("method", "").startswith("process/")
                            for message in one.messages
                        )
                    )
                    for argv in (
                        ["echo", "$HOME"],
                        ["bash", "-lc", "echo $HOME"],
                        ["sh", "-lc", "echo $HOME"],
                        ["zsh", "-lc", "echo $HOME"],
                    ):
                        home = await host.request(
                            one, "command/exec", {"command": argv}
                        )
                        self.assertEqual(home["stdout"], str(project) + "\n")
                    listing = await host.request(
                        one,
                        "command/exec",
                        {"command": ["ls", "-a"], "cwd": str(project)},
                    )
                    self.assertEqual(listing["exitCode"], 0)
                    self.assertIn("visible.txt", listing["stdout"])
                    with self.assertRaises(ValueError):
                        await host.request(
                            one,
                            "command/exec",
                            {"command": ["sh", "-c", "rm -rf /"]},
                        )
                    with self.assertRaises(ValueError):
                        await host.request(
                            one,
                            "process/spawn",
                            {
                                "processHandle": "bad",
                                "command": ["pwd"],
                                "env": {"X": "y"},
                                "tty": True,
                            },
                        )
                    with self.assertRaises(ValueError):
                        await host.request(
                            one,
                            "process/spawn",
                            {"processHandle": "env", "command": ["pwd"], "env": {}},
                        )
                    await host.request(
                        one,
                        "process/spawn",
                        {
                            "processHandle": "read",
                            "command": ["cat"],
                            "streamStdin": True,
                            "streamStdoutStderr": True,
                        },
                    )
                    with self.assertRaises(ValueError):
                        await host.request(
                            two,
                            "process/writeStdin",
                            {"processHandle": "read", "deltaBase64": "eA=="},
                        )
                    await host.request(
                        one,
                        "process/writeStdin",
                        {
                            "processHandle": "read",
                            "deltaBase64": "eA==",
                            "closeStdin": True,
                        },
                    )
                    async with asyncio.timeout(2):
                        while not any(
                            m.get("method") == "process/exited" for m in one.messages
                        ):
                            await asyncio.sleep(0.005)
                    self.assertTrue(
                        any(
                            m.get("method") == "process/outputDelta"
                            for m in one.messages
                        ),
                        repr(one.messages),
                    )
                    started = await host.request(
                        one, "thread/start", {"cwd": str(project), "historyMode": "paginated"}
                    )
                    thread = started["thread"]["id"]
                    shell_reply = await host.request(
                        one,
                        "thread/shellCommand",
                        {"threadId": thread, "command": "pwd"},
                    )
                    self.assertEqual(shell_reply, {})
                    notices = [m["params"]["turn"] for m in one.messages
                               if m.get("method") in ("turn/started", "turn/completed")
                               and m["params"]["threadId"] == thread]
                    self.assertEqual([n["itemsView"] for n in notices], ["notLoaded", "summary"])
                    self.assertEqual([len(n["items"]) for n in notices], [0, 1])
                    turns = host.store.turns(thread)
                    self.assertEqual(len(turns), 1)
                    self.assertEqual(turns[0]["items"][0]["type"], "userMessage")
                    self.assertEqual(turns[0]["items"][1]["type"], "agentMessage")
                    self.assertEqual(
                        await host.request(
                            one,
                            "thread/backgroundTerminals/list",
                            {"threadId": thread},
                        ),
                        {"data": [], "nextCursor": None},
                    )
                    self.assertEqual(
                        await host.request(
                            one,
                            "thread/backgroundTerminals/terminate",
                            {"threadId": thread, "terminalId": "missing"},
                        ),
                        {"terminated": False},
                    )
                finally:
                    await host.close()

    @unittest.skipUnless(os.name == "posix", "PTY is available only on POSIX")
    async def test_fixed_cat_pty_resize_streaming_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            project = base / "project"
            project.mkdir()
            profile = config.Profile(
                "synthetic", "Synthetic", "synthetic", "/unused", project, ("",), {}
            )
            cfg = SimpleNamespace(limit=2, global_limit=4, approval=1, idle=60)
            with (
                patch.object(config, "HOME", base / "state"),
                patch.object(engine, "HOME", base / "state"),
            ):
                host = engine.Host(cfg, profile, "test", {}, Backend)
                one, two = Client(), Client()
                try:
                    await host.request(
                        one,
                        "process/spawn",
                        {
                            "processHandle": "pty",
                            "command": ["/bin/cat"],
                            "tty": True,
                            "streamStdin": True,
                            "size": {"rows": 20, "cols": 70},
                        },
                    )
                    await host.request(
                        one,
                        "process/resizePty",
                        {"processHandle": "pty", "size": {"rows": 24, "cols": 90}},
                    )
                    with self.assertRaises(ValueError):
                        await host.request(
                            two,
                            "process/resizePty",
                            {"processHandle": "pty", "size": {"rows": 1, "cols": 1}},
                        )
                    await host.request(
                        one,
                        "process/writeStdin",
                        {"processHandle": "pty", "deltaBase64": "aGkK"},
                    )
                    async with asyncio.timeout(2):
                        while not any(
                            msg.get("method") == "process/outputDelta"
                            for msg in one.messages
                        ):
                            await asyncio.sleep(0.005)
                    await host.request(one, "process/kill", {"processHandle": "pty"})
                    async with asyncio.timeout(2):
                        while not any(
                            msg.get("method") == "process/exited"
                            and msg.get("params", {}).get("processHandle") == "pty"
                            for msg in one.messages
                        ):
                            await asyncio.sleep(0.005)
                    self.assertEqual(one.messages[-1]["params"]["stdout"], "")
                    self.assertFalse(
                        any(
                            key[1] == "pty"
                            for key in engine.host_ops._state(host).processes
                        )
                    )
                    with self.assertRaises(ValueError):
                        await host.request(
                            one,
                            "process/spawn",
                            {
                                "processHandle": "bad-size",
                                "command": ["/bin/cat"],
                                "tty": True,
                                "size": {"rows": 0, "cols": 10},
                            },
                        )
                    await host.request(
                        one,
                        "process/spawn",
                        {
                            "processHandle": "timeout",
                            "command": ["/bin/cat"],
                            "tty": True,
                            "timeoutMs": 100,
                        },
                    )
                    async with asyncio.timeout(2):
                        while any(
                            key[1] == "timeout"
                            for key in engine.host_ops._state(host).processes
                        ):
                            await asyncio.sleep(0.005)
                    await host.request(
                        one,
                        "process/spawn",
                        {
                            "processHandle": "disconnect",
                            "command": ["/bin/cat"],
                            "tty": True,
                        },
                    )
                    orphan = engine.host_ops._state(host).processes[
                        (id(one), "disconnect")
                    ]
                    host.disconnect(one)
                    async with asyncio.timeout(2):
                        while orphan["proc"].returncode is None:
                            await asyncio.sleep(0.005)
                finally:
                    await host.close()


class ConnectionSchedulingTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_message_does_not_block_later_process_control(self):
        class Profile:
            key = "synthetic"

        class Host:
            profile = Profile()

            def __init__(self):
                self.started = asyncio.Event()
                self.stopped = asyncio.Event()
                self.ordinary = asyncio.Event()

            async def handle(self, conn, msg, trace=None):
                method = msg["method"]
                if method == "initialize":
                    return 0
                if method == "process/spawn":
                    self.started.set()
                    await self.stopped.wait()
                elif method == "model/list":
                    self.ordinary.set()
                elif method == "process/kill":
                    self.stopped.set()
                return 0

            def disconnect(self, conn):
                self.stopped.set()

        class Transport:
            async def call(self, *args, **kwargs):
                return {}

        host = Host()
        connection = Connection(Transport(), host, "c", lambda *args: {})
        try:

            async def send(method, ident):
                await connection.queue.put(
                    (time.monotonic(), {"id": ident, "method": method, "params": {}})
                )

            await send("initialize", 1)
            await send("process/spawn", 2)
            await host.started.wait()
            await send("model/list", 3)
            await asyncio.wait_for(host.ordinary.wait(), 1)
            await send("process/kill", 4)
            await asyncio.wait_for(host.stopped.wait(), 1)
        finally:
            connection.disconnect()
            await asyncio.gather(connection.task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
