"""Synthetic tests for Freehand's optional workspace hints and prewarming."""

import asyncio
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agw import freehand_worker as worker, native
from agw.backend import Context


class RepositoryHintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="freehand-context-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "workspace"
        self.cwd = self.root / "sub" / "leaf"
        self.cwd.mkdir(parents=True)
        self.outside = self.base / "outside"
        self.outside.mkdir()

    def test_empty_and_parent_boundary(self):
        (self.base / ".git").mkdir()
        self.assertIsNone(worker.repository_hint(self.cwd, self.root))
        self.assertIsNone(worker.repository_hint(self.outside, self.root))
        self.assertIsNone(
            worker.repository_hint(self.root / ".." / "outside", self.root)
        )
        self.assertIsNone(worker.repository_hint(Path("relative"), self.root))

    def test_directory_and_worktree_marker_are_metadata_only(self):
        marker = self.root / ".git"
        marker.mkdir()
        with (
            patch.object(Path, "read_text", side_effect=AssertionError("read")),
            patch("subprocess.run", side_effect=AssertionError("git")),
        ):
            self.assertEqual(worker.repository_hint(self.cwd, self.root), self.root)
        marker.rmdir()
        marker.write_text("gitdir: /untrusted/target\n")
        with patch.object(Path, "read_text", side_effect=AssertionError("read")):
            self.assertEqual(worker.repository_hint(self.cwd, self.root), self.root)
        (self.cwd / ".git").mkdir()
        self.assertEqual(worker.repository_hint(self.cwd, self.root), self.cwd)

    def test_git_symlink_is_never_followed(self):
        (self.outside / ".git").mkdir()
        (self.root / ".git").symlink_to(self.outside / ".git", target_is_directory=True)
        self.assertIsNone(worker.repository_hint(self.cwd, self.root))

    def test_intermediate_symlink_cannot_probe_outside(self):
        (self.outside / ".git").mkdir()
        (self.outside / "nested").mkdir()
        (self.root / ".git").mkdir()
        link = self.root / "link"
        link.symlink_to(self.outside, target_is_directory=True)
        self.assertIsNone(worker.repository_hint(link, self.root))
        self.assertIsNone(worker.repository_hint(link / "nested", self.root))

    def test_boundary_symlink_and_excessive_depth_are_rejected(self):
        link = self.base / "linked-workspace"
        link.symlink_to(self.root, target_is_directory=True)
        (self.root / ".git").mkdir()
        self.assertIsNone(worker.repository_hint(link / "sub", link))
        deep = self.root.joinpath(*("child" for _ in range(32)))
        deep.mkdir(parents=True)
        self.assertIsNone(worker.repository_hint(deep, self.root))

    def test_setup_caches_hint_and_preserves_project_trust(self):
        (self.root / ".git").mkdir()
        seen = []
        events = []
        git_root = lambda path: "original"

        def context(path, *, project):
            seen.append((worker_session.git_root(path), project))
            return "context"

        worker_session = SimpleNamespace(context_block=context, git_root=git_root)
        with (
            patch.object(worker, "send", events.append),
            patch.object(
                worker, "repository_hint", wraps=worker.repository_hint
            ) as hint,
        ):
            worker.setup_context(worker_session, self.cwd, self.root)
            self.assertEqual(
                worker_session.context_block(self.cwd, project=False), "context"
            )
            self.assertEqual(
                worker_session.context_block(self.cwd, project=False), "context"
            )
            self.assertEqual(
                worker_session.context_block(self.cwd, project=True), "context"
            )
            self.assertEqual(hint.call_count, 1)
        self.assertEqual(
            seen, [(self.root, False), (self.root, False), ("original", True)]
        )
        self.assertIs(worker_session.git_root, git_root)
        self.assertTrue(all(set(e) == {"type", "stage"} for e in events))

    def test_timeout_is_optional_and_does_not_use_late_result(self):
        entered, release, finished = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        events, seen = [], []
        git_root = lambda path: "original"
        session = SimpleNamespace(git_root=git_root)
        session.context_block = lambda path, **kw: seen.append(session.git_root(path))

        def slow_hint(cwd, boundary):
            entered.set()
            try:
                release.wait(3)
                return boundary
            finally:
                finished.set()

        with (
            patch.object(worker, "send", events.append),
            patch.object(worker, "repository_hint", slow_hint),
        ):
            worker.setup_context(session, self.cwd, self.root)
            try:
                self.assertTrue(entered.wait(2))
                start = time.monotonic()
                session.context_block(self.cwd, project=False)
                self.assertLess(time.monotonic() - start, 2)
                self.assertEqual(seen, [None])
                self.assertIn("context/hintTimeout", [e["stage"] for e in events])
                self.assertIs(session.git_root, git_root)
            finally:
                release.set()
                self.assertTrue(finished.wait(2))

    def test_exception_restores_original_git_root(self):
        git_root = lambda path: "original"

        def fail(path, **kwargs):
            raise ValueError("synthetic")

        session = SimpleNamespace(context_block=fail, git_root=git_root)
        with patch.object(worker, "send"):
            worker.setup_context(session, self.cwd, self.root)
            with self.assertRaises(ValueError):
                session.context_block(self.cwd, project=False)
        self.assertIs(session.git_root, git_root)

    def test_wait_budget_is_bounded(self):
        waits = []

        class Pending:
            def wait(self, timeout):
                waits.append(timeout)
                return False

            def set(self):
                pass

        class DeferredThread:
            def __init__(self, **kwargs):
                pass

            def start(self):
                pass

        git_root = lambda path: "original"
        session = SimpleNamespace(git_root=git_root)
        session.context_block = lambda path, **kw: session.git_root(path)
        with (
            patch.object(
                worker,
                "threading",
                SimpleNamespace(Event=Pending, Thread=DeferredThread),
            ),
            patch.object(worker, "send"),
        ):
            worker.setup_context(session, self.cwd, self.root)
            self.assertIsNone(session.context_block(self.cwd, project=False))
        self.assertEqual(waits, [0.15])
        self.assertIs(session.git_root, git_root)


class FreehandPrepareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="freehand-prepare-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "python").touch()
        self.ctx = Context(
            "freehand",
            self.root,
            self.root / "state",
            str(self.root / "freehand"),
            {"HOME": str(self.root / "home")},
            "openai/gpt-6-luna",
            options={
                "provider": "openai-responses",
                "api_base": "https://ai-gateway.scoheart.com/api/model/v1",
                "_agw_host_id": "freehand-local",
            },
            workspace_root=self.root,
        )
        self.backend = native.Freehand(self.ctx)
        self.proc = SimpleNamespace(
            returncode=None, pid=12345, wait=AsyncMock(return_value=0)
        )

    async def test_prepare_sends_only_init_and_keeps_key_out_of_process_arguments(self):
        async def spawn(*args):
            self.backend.proc = self.proc

        emit = AsyncMock()
        with (
            patch.object(self.backend, "spawn", side_effect=spawn) as launch,
            patch.object(self.backend, "write", new_callable=AsyncMock) as write,
            patch.object(native, "gateway_profile", return_value=("new-profile", "provider", "openai-responses", "openai/gpt-6-luna", {}, {})),
            patch.object(native, "read_gateway_key", return_value="synthetic-key") as key,
        ):
            await self.backend.prepare(emit)
            await self.backend.prepare(emit)
        launch.assert_awaited_once()
        argv, env, pipe = launch.await_args.args
        self.assertTrue(pipe)
        self.assertNotIn("synthetic-key", repr(argv) + repr(env))
        self.assertIn("-I", argv)
        self.assertIn("-B", argv)
        write.assert_awaited_once()
        init = write.await_args.args[0]
        self.assertEqual(init["op"], "init")
        self.assertEqual(init["chat_key"], "synthetic-key")
        self.assertEqual(init["workspace_root"], str(self.root))
        self.assertNotIn("prompt", init)
        self.assertTrue(self.backend.initializing)
        key.assert_called_once()

    async def test_key_or_write_failure_stops_owned_process(self):
        for failure in ("key", "write"):
            with self.subTest(failure=failure):
                backend = native.Freehand(self.ctx)

                async def spawn(*args):
                    backend.proc = self.proc

                key = (
                    patch.object(
                        native, "read_gateway_key", side_effect=ValueError("synthetic")
                    )
                    if failure == "key"
                    else patch.object(native, "read_gateway_key", return_value="synthetic")
                )
                with (
                    patch.object(backend, "spawn", side_effect=spawn),
                    patch.object(native, "gateway_profile", return_value=("new-profile", "provider", "openai-responses", "openai/gpt-6-luna", {}, {})),
                    key,
                    patch.object(
                        backend,
                        "write",
                        new_callable=AsyncMock,
                        side_effect=OSError("synthetic"),
                    ),
                    patch.object(native.os, "killpg") as kill,
                ):
                    with self.assertRaises((ValueError, OSError)):
                        await backend.prepare(AsyncMock())
                kill.assert_called_once_with(self.proc.pid, native.signal.SIGTERM)
                self.assertIsNone(backend.proc)
                self.assertFalse(backend.initializing)

    async def test_cancel_during_prepare_stops_owned_process(self):
        async def spawn(*args):
            self.backend.proc = self.proc

        with (
            patch.object(self.backend, "spawn", side_effect=spawn),
            patch.object(native, "gateway_profile", return_value=("new-profile", "provider", "openai-responses", "openai/gpt-6-luna", {}, {})),
            patch.object(native, "read_gateway_key", return_value="synthetic"),
            patch.object(native.os, "killpg") as kill,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await self.backend.prepare(
                    AsyncMock(side_effect=asyncio.CancelledError)
                )
        kill.assert_called_once_with(self.proc.pid, native.signal.SIGTERM)
        self.assertIsNone(self.backend.proc)
