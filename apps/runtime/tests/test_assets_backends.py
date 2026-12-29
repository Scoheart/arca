"""Host-level attachment transport checks for every native adapter kind."""

import asyncio
import base64
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import assets, config, engine
from agw.backend import Backend
from agw.catalog import ADAPTERS
from agw.cli_backends import Pi

EXPECTED_ATTACHMENT_BACKENDS = frozenset({
    "amp", "antigravity", "auggie", "claude", "cline", "codebuddy", "codex",
    "copilot", "cursor", "devin", "droid", "dsh", "freehand", "gemini",
    "goose", "grok", "junie", "kilo", "kimi", "kiro", "minimax", "opencode",
    "pi", "qoder", "qwen", "vibe", "zcode",
})


class Ready:
    async def ready(self):
        return None

    async def close(self):
        return None


class AttachmentProbe(Backend):
    """A loopback worker probe that reads through the real sandbox context."""

    def __init__(self, ctx):
        super().__init__(ctx)
        self.received = []
        self.gate = None

    async def run(self, prompt, emit, approve):
        refs = self.ctx.options.get("_agw_attachment_files")
        if not refs:
            raise AssertionError("admitted turn did not reach its worker attachment context")
        if self.ctx.agent == "pi":
            payload = Pi(self.ctx)._native_images(refs)
            data = base64.b64decode(payload[0]["data"], validate=True)
        else:
            ref = refs[0]
            proc = await self.ctx.launch(["/bin/cat", ref["path"]], stdin=False)
            stdout, _stderr = await asyncio.wait_for(proc.communicate(), 10)
            if proc.returncode:
                raise AssertionError("worker sandbox could not read its private attachment")
            data = stdout
        self.received.append((str(self.ctx.state), refs[0]["path"], data))
        if self.gate is not None:
            await self.gate.wait()
        await emit({"type": "text", "delta": "synthetic attachment received"})


class NativeAttachmentHostTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_native_kinds_route_upload_turn_fork_and_generation(self):
        kinds = sorted(set(ADAPTERS) - {"echo"})
        self.assertEqual(set(kinds), EXPECTED_ATTACHMENT_BACKENDS)
        self.assertEqual(len(kinds), 27)
        for kind in kinds:
            with self.subTest(kind=kind):
                await self._exercise(kind)

    async def _exercise(self, kind):
        temporary = tempfile.TemporaryDirectory(prefix="agw-native-assets-")
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        home, project = base / "gateway", base / "project"
        home.mkdir(mode=0o700)
        project.mkdir()
        self.enterContext(patch.object(config, "HOME", home))
        self.enterContext(patch.object(engine, "HOME", home))
        profile = config.Profile(kind, kind, kind, "/bin/true", project, ("fixture-model",), {})
        if sys.platform == "linux":
            # This fixture launches /bin/cat, not the vendor executable. Use
            # the real Linux worker isolation for every synthetic adapter.
            from agw import linux_worker
            runtime = base / "fixture-runtime"
            (runtime / "bin").mkdir(parents=True)
            (runtime / "bin/python").symlink_to("/usr/bin/python3")
            (runtime / "pyvenv.cfg").touch()
            sandbox_profile = config.Profile(
                "freehand", "freehand", "probe", str(runtime / "bin/freehand"),
                project, ("fixture-model",),
                {"provider": "openai-chat", "api_base": "http://127.0.0.1:9999/v1"},
            )
            self.enterContext(patch.object(
                config, "sandbox",
                lambda _profile, state, *_: linux_worker.sandbox(sandbox_profile, state),
            ))
        workers = []
        gate = asyncio.Event()
        gate.set()

        def factory(ctx):
            worker = AttachmentProbe(ctx)
            if kind == "opencode":
                worker.gate = gate
            workers.append(worker)
            return worker

        host = engine.Host(
            SimpleNamespace(limit=2, global_limit=2, approval=5, idle=60),
            profile,
            "test-account",
            {},
            factory,
        )
        host.discovery = Ready()
        self.addAsyncCleanup(host.close)
        messages = []

        async def conn(message):
            messages.append(message)

        counter = 0

        async def request(method, params):
            nonlocal counter
            counter += 1
            ident = f"{kind}-{counter}"
            await host.handle(conn, {"id": ident, "method": method, "params": params})
            response = next(message for message in reversed(messages) if message.get("id") == ident)
            self.assertNotIn("error", response, (kind, method, response.get("error")))
            return response["result"]

        started = await request("thread/start", {"cwd": str(project)})
        thread_id = started["thread"]["id"]
        self.assertTrue((await request("fs/getMetadata", {"path": str(project)}))["isDirectory"])
        rejected_id = f"{kind}-offscope-write"
        await host.handle(
            conn,
            {"id": rejected_id, "method": "fs/writeFile", "params": {"path": str(project / "never-created.txt"), "dataBase64": base64.b64encode(b"denied").decode()}},
        )
        rejected = next(message for message in reversed(messages) if message.get("id") == rejected_id)
        self.assertEqual(rejected["error"]["code"], -32601)
        self.assertFalse((project / "never-created.txt").exists())
        staging = f"/tmp/codex-remote-attachments/{kind}-first"
        await request("fs/createDirectory", {"path": staging})
        image = b"\x89PNG\r\n\x1a\n" + kind.encode() + b" isolated loopback image"
        image_path = staging + "/fixture.png"
        await request("fs/writeFile", {"path": image_path, "dataBase64": base64.b64encode(image).decode()})
        self.assertEqual(base64.b64decode((await request("fs/readFile", {"path": image_path}))["dataBase64"]), image)
        await self._send_turn(request, messages, kind, thread_id, "first", image_path, image)
        first_ref = assets._reference_files(host, thread_id, "first")
        self.assertEqual(len(first_ref), 1)
        self.assertEqual(Path(first_ref[0]["path"]).read_bytes(), image)
        duplicate_image = b"\x89PNG\r\n\x1a\n" + kind.encode() + b" must not replace replay"
        duplicate_path = await self._upload(request, kind, "duplicate", duplicate_image)
        replay = await request(
            "turn/start",
            {"threadId": thread_id, "clientUserMessageId": "first", "input": [{"type": "text", "text": "Read the isolated test image"}, {"type": "localImage", "path": duplicate_path}]},
        )
        self.assertEqual(replay["turn"]["id"], next(message["params"]["turn"]["id"] for message in messages if message.get("method") == "turn/completed"))
        self.assertEqual(len(assets._reference_files(host, thread_id, "first")), 1)

        if kind == "opencode":
            before_failure = set((Path(host.engines[thread_id].ctx.state) / "attachments").glob("*.png"))
            failed_image = await self._upload(request, kind, "commit-failure", b"\x89PNG\r\n\x1a\ncommit fail")
            failed_params = {"threadId": thread_id, "clientUserMessageId": "commit-failure", "input": [{"type": "text", "text": "will not be admitted"}, {"type": "localImage", "path": failed_image}]}
            with patch.object(assets, "commit_turn_refs", side_effect=ValueError("injected commit failure")):
                await host.handle(conn, {"id": "commit-failure", "method": "turn/start", "params": failed_params})
            self.assertNotIn("result", next(m for m in reversed(messages) if m.get("id") == "commit-failure"))
            self.assertIsNone(host.store.duplicate(thread_id, "commit-failure"))
            self.assertEqual(set((Path(host.engines[thread_id].ctx.state) / "attachments").glob("*.png")), before_failure)

            failed_queue_image = await self._upload(request, kind, "queue-commit-failure", b"\x89PNG\r\n\x1a\nqueue commit fail")
            with patch.object(assets, "commit_turn_refs", side_effect=ValueError("injected queue commit failure")):
                await host.handle(conn, {"id": "queue-commit-failure", "method": "thread/queue/add", "params": {"threadId": thread_id, "clientUserMessageId": "queue-commit-failure", "input": [{"type": "localImage", "path": failed_queue_image}]}})
            self.assertNotIn("result", next(m for m in reversed(messages) if m.get("id") == "queue-commit-failure"))
            self.assertEqual((await request("thread/queue/list", {"threadId": thread_id}))['data'], [])
            self.assertEqual(set((Path(host.engines[thread_id].ctx.state) / "attachments").glob("*.png")), before_failure)

            gate.clear()
            hold_image = await self._upload(request, kind, "busy-held", b"\x89PNG\r\n\x1a\nheld")
            await request("turn/start", {"threadId": thread_id, "clientUserMessageId": "busy-held", "input": [{"type": "localImage", "path": hold_image}]})
            async with asyncio.timeout(3):
                while thread_id not in host.active:
                    await asyncio.sleep(0.01)
            before_busy = set((Path(host.engines[thread_id].ctx.state) / "attachments").glob("*.png"))
            retry_image = await self._upload(request, kind, "busy-retry", b"\x89PNG\r\n\x1a\nretry")
            await host.handle(conn, {"id": "busy-retry", "method": "turn/start", "params": {"threadId": thread_id, "clientUserMessageId": "busy-retry", "input": [{"type": "localImage", "path": retry_image}]}})
            busy_reply = next(m for m in reversed(messages) if m.get("id") == "busy-retry")
            self.assertIn("Thread is busy", busy_reply["error"]["message"])
            self.assertEqual(set((Path(host.engines[thread_id].ctx.state) / "attachments").glob("*.png")), before_busy)
            gate.set()
            held_turn = host.active[thread_id].turn["id"]
            async with asyncio.timeout(10):
                while not any(m.get("method") == "turn/completed" and m.get("params", {}).get("turn", {}).get("id") == held_turn for m in messages):
                    await asyncio.sleep(0.01)

        queue_id = "queued-image"
        queued_image = b"\x89PNG\r\n\x1a\n" + kind.encode() + b" queued"
        queued_path = await self._upload(request, kind, "queued-add", queued_image)
        added = await request(
            "thread/queue/add",
            {"threadId": thread_id, "clientUserMessageId": queue_id, "input": [{"type": "text", "text": "queue an image"}, {"type": "localImage", "path": queued_path}]},
        )
        queued = added["queuedSubmission"]
        self.assertNotIn(queued_path, str(queued))
        self.assertEqual(Path(assets._reference_files(host, thread_id, queue_id)[0]["path"]).read_bytes(), queued_image)
        replacement = b"\x89PNG\r\n\x1a\n" + kind.encode() + b" replacement"
        replacement_path = await self._upload(request, kind, "queued-update", replacement)
        await request(
            "thread/queue/update",
            {"threadId": thread_id, "queuedSubmissionId": queued["id"], "input": [{"type": "text", "text": "replace queued image"}, {"type": "localImage", "path": replacement_path}]},
        )
        refs = assets._reference_files(host, thread_id, queue_id)
        self.assertEqual(len(refs), 1)
        self.assertEqual(Path(refs[0]["path"]).read_bytes(), replacement)
        stable_ref_path = refs[0]["path"]
        failed_replacement = await self._upload(request, kind, "queued-update-failure", b"\x89PNG\r\n\x1a\nfailed replacement")
        with patch.object(assets, "commit_turn_refs", side_effect=ValueError("injected replacement failure")):
            await host.handle(
                conn,
                {"id": "queued-update-failure", "method": "thread/queue/update", "params": {"threadId": thread_id, "queuedSubmissionId": queued["id"], "input": [{"type": "text", "text": "failed update"}, {"type": "localImage", "path": failed_replacement}]}},
            )
        failed_update_reply = next(m for m in reversed(messages) if m.get("id") == "queued-update-failure")
        self.assertNotIn("result", failed_update_reply)
        refs = assets._reference_files(host, thread_id, queue_id)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["path"], stable_ref_path)
        self.assertEqual(Path(refs[0]["path"]).read_bytes(), replacement)
        await request("thread/queue/delete", {"threadId": thread_id, "queuedSubmissionId": queued["id"]})
        self.assertEqual(assets._reference_files(host, thread_id, queue_id), [])

        fork = await request("thread/fork", {"threadId": thread_id})
        fork_id = fork["thread"]["id"]
        inherited = assets._reference_files(host, fork_id, "first")
        self.assertEqual(len(inherited), 1)
        self.assertEqual(Path(inherited[0]["path"]).read_bytes(), image)
        self.assertTrue(Path(inherited[0]["path"]).is_relative_to(Path(home / "workers" / kind / "threads" / "test-account" / fork_id / "sessions")))

        second = b"\x89PNG\r\n\x1a\n" + kind.encode() + b" fork generation payload"
        await request("fs/createDirectory", {"path": staging + "-fork"})
        second_upload = staging + "-fork/fixture.png"
        await request("fs/writeFile", {"path": second_upload, "dataBase64": base64.b64encode(second).decode()})
        await self._send_turn(request, messages, kind, fork_id, "after-fork", second_upload, second)
        worker = host.engines[fork_id]
        state, path, observed = worker.received[-1]
        self.assertEqual(observed, second)
        self.assertTrue(Path(path).is_relative_to(Path(state) / "attachments"))
        self.assertFalse(any("/tmp/codex-remote-attachments" in str(message) for message in messages))

    async def _send_turn(self, request, messages, kind, thread_id, client_id, image_path, image):
        turn = await request(
            "turn/start",
            {
                "threadId": thread_id,
                "clientUserMessageId": client_id,
                "input": [
                    {"type": "text", "text": "Read the isolated test image"},
                    {"type": "localImage", "path": image_path},
                ],
            },
        )
        turn_id = turn["turn"]["id"]
        async with asyncio.timeout(10):
            while not any(
                message.get("method") == "turn/completed"
                and message.get("params", {}).get("turn", {}).get("id") == turn_id
                for message in messages
            ):
                await asyncio.sleep(0.01)

    async def _upload(self, request, kind, suffix, image):
        staging = f"/tmp/codex-remote-attachments/{kind}-{suffix}"
        await request("fs/createDirectory", {"path": staging})
        path = staging + "/fixture.png"
        await request("fs/writeFile", {"path": path, "dataBase64": base64.b64encode(image).decode()})
        return path
