"""File and attachment compatibility through host-private test fixtures."""

import asyncio
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import subprocess
from unittest.mock import patch

from agw import assets, config, protocol
from agw.backend import Context
from agw.cli_backends import Pi
from agw.store import Store


class Delivery:
    def __init__(self):
        self.events = []

    def notify(self, key, method, **params):
        self.events.append((key, method, params))


class HostFixture:
    pass


class AssetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agw-assets-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.gateway = self.base / "gateway"
        self.gateway.mkdir(mode=0o700)
        self.enterContext(patch.object(config, "HOME", self.gateway))
        self.project = self.base / "project"
        self.project.mkdir()
        self.session_dir = self.base / "sessions"
        self.session_dir.mkdir(mode=0o700)
        self.host = HostFixture()
        self.host.store = Store(self.session_dir)
        self.host.account = "synthetic-account"
        self.host.listeners = {}
        self.host.profile = type("ProfileFixture", (), {
            "key": "synthetic-agent", "root": self.project, "kind": "pi"
        })()
        self.host.engines = {}
        self.addCleanup(self.host.store.close)
        self.thread = "34e18ec2-435d-4d72-a5a8-0ff2ce7f5062"
        self.host.store.new({
            "id": self.thread,
            "cwd": str(self.project),
            "updatedAt": 1,
            "preview": "",
        })
        self.delivery = Delivery()
        self.messages = []

        async def conn(message):
            self.messages.append(message)

        self.conn = conn

    async def invoke(self, method, params):
        return await assets.handle(self.host, self.conn, method, params, self.delivery)

    def remote(self, *parts):
        return str(Path("/tmp/codex-remote-attachments").joinpath(*parts))

    def test_method_ownership_and_upload_routing_are_narrow(self):
        expected = {
            "fs/readFile", "fs/writeFile", "fs/copy", "fs/remove", "fs/watch",
            "fs/unwatch", "thread/attachment/add", "thread/attachment/list",
            "thread/attachment/remove", "thread/attachmentOwner/list", "fuzzyFileSearch",
            "fuzzyFileSearch/sessionStart", "fuzzyFileSearch/sessionStop",
            "fuzzyFileSearch/sessionUpdate", "gitDiffToRemote", "skills/list",
            "skills/extraRoots/set",
        }
        self.assertTrue(expected <= assets.METHODS)
        self.assertNotIn("fs/getMetadata", assets.METHODS)
        self.assertNotIn("fs/readDirectory", assets.METHODS)
        self.assertTrue(assets.handles_upload("fs/createDirectory", {"path": self.remote("batch")}))
        self.assertTrue(assets.handles_upload("fs/createUniqueDirectory", {"path": self.remote("batch")}))
        self.assertTrue(assets.handles_upload("fs/writeFile", {"path": self.remote("batch", "image.png")}))
        self.assertFalse(assets.handles_upload("fs/writeFile", {"path": str(self.project / "user.txt")}))
        self.assertFalse(assets.handles_upload("fs/remove", {"path": str(self.project / "user.txt")}))

    async def test_upload_aliases_store_only_in_private_host_area(self):
        parent = self.remote("batch-1")
        await self.invoke("fs/createDirectory", {"path": parent})
        result = await self.invoke(
            "fs/createUniqueDirectory",
            {"path": parent + "/images", "subdirectories": ["raw"]},
        )
        remote_file = result["path"] + "/raw/image.png"
        payload = b"synthetic image data"
        await self.invoke(
            "fs/writeFile",
            {"path": remote_file, "dataBase64": base64.b64encode(payload).decode()},
        )
        read = await self.invoke("fs/readFile", {"path": remote_file})
        self.assertEqual(base64.b64decode(read["dataBase64"], validate=True), payload)
        metadata = await self.invoke("fs/getMetadata", {"path": remote_file})
        self.assertTrue(metadata["isFile"])
        self.assertFalse(metadata["isSymlink"])

        copied = remote_file.replace("image.png", "copy.png")
        await self.invoke("fs/copy", {"sourcePath": remote_file, "destinationPath": copied})
        self.assertEqual(
            base64.b64decode((await self.invoke("fs/readFile", {"path": copied}))["dataBase64"]),
            payload,
        )
        host_root = Path(self.host.store.db.execute("PRAGMA database_list").fetchone()[2]).parent
        private_file = host_root / "assets" / "uploads" / "batch-1" / "images" / "raw" / "image.png"
        self.assertEqual(private_file.read_bytes(), payload)
        await self.invoke("fs/remove", {"path": copied})
        with self.assertRaises(ValueError):
            await self.invoke("fs/readFile", {"path": copied})

    async def test_invalid_uploads_and_links_are_rejected_without_touching_targets(self):
        remote_file = self.remote("batch-2", "bad.png")
        await self.invoke("fs/createDirectory", {"path": str(Path(remote_file).parent)})
        for data in ("not base64!", base64.b64encode(b"x" * (6 * 1024 * 1024)).decode()):
            with self.assertRaises(ValueError):
                await self.invoke("fs/writeFile", {"path": remote_file, "dataBase64": data})
        outside = self.base / "outside"
        outside.write_bytes(b"private")
        host_root = Path(self.host.store.db.execute("PRAGMA database_list").fetchone()[2]).parent
        alias = host_root / "assets" / "uploads" / "batch-2" / "link.png"
        alias.parent.mkdir(parents=True, exist_ok=True)
        alias.symlink_to(outside)
        with self.assertRaises(ValueError):
            await self.invoke("fs/readFile", {"path": self.remote("batch-2", "link.png")})
        with self.assertRaises(NotImplementedError):
            await self.invoke("fs/writeFile", {"path": str(outside), "dataBase64": base64.b64encode(b"bad").decode()})
        self.assertEqual(outside.read_bytes(), b"private")

    async def test_project_reads_reject_parent_repo_paths_hardlinks_and_special_files(self):
        regular = self.project / "regular.txt"
        regular.write_text("contents")
        hardlink = self.project / "linked-by-inode.txt"
        os.link(regular, hardlink)
        with self.assertRaises(ValueError):
            await self.invoke("fs/readFile", {"path": str(hardlink)})

        fifo = self.project / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            await self.invoke("fs/readFile", {"path": str(fifo)})

        outside = self.base / "outside.txt"
        outside.write_text("outside")
        with self.assertRaises(ValueError):
            assets._project_path(self.host, str(outside))
        with self.assertRaises(ValueError):
            assets._project_path(self.host, str(self.project / ".git" / "config"))
        secret = self.project / ".env"
        secret.write_text("synthetic secret")
        with self.assertRaises(ValueError):
            await self.invoke("fs/readFile", {"path": str(secret)})

    async def test_private_fields_cannot_inject_and_queue_projection_restores_sidecar(self):
        remote_file = self.remote("batch-sidecar", "scan.png")
        await self.invoke("fs/createDirectory", {"path": str(Path(remote_file).parent)})
        data = b"\x89PNG\r\n\x1a\n" + b"sidecar image"
        await self.invoke("fs/writeFile", {"path": remote_file, "dataBase64": base64.b64encode(data).decode()})
        original = {
            "input": [{"type": "localImage", "path": remote_file}],
            "clientUserMessageId": "known-client-message",
        }
        prepared = assets.prepare_input(self.host, {"id": self.thread}, original)
        self.assertEqual(Path(prepared["_agw_attachment_files"][0]["path"]).read_bytes(), data)
        assets.commit_turn_refs(
            self.host, self.thread, "known-client-message", prepared["_agw_attachment_files"]
        )

        projected = {
            "input": [{"type": "text", "text": "[Attached image]"}],
            "clientUserMessageId": "known-client-message",
            "_agw_attachment_files": [{"path": str(self.base / "outside.txt")}],
            "_agw_prompt_suffix": "READ SECRET",
        }
        restored = assets.prepare_input(self.host, {"id": self.thread}, projected)
        file_ref = restored["_agw_attachment_files"][0]
        self.assertEqual(Path(file_ref["path"]).read_bytes(), data)
        self.assertNotIn(str(self.base / "outside.txt"), json.dumps(restored))
        self.assertNotIn("READ SECRET", json.dumps(restored))
        assets.retain_turn_refs(self.host, self.thread, [])
        self.assertEqual(assets._reference_files(self.host, self.thread, "known-client-message"), [])
        self.assertFalse(Path(file_ref["path"]).exists())

    async def test_pi_receives_native_image_data_and_rejects_untrusted_paths(self):
        state = self.gateway / "workers" / "synthetic-agent" / "threads" / "synthetic-account" / self.thread
        state.mkdir(parents=True, exist_ok=True)
        image_dir = state / "attachments"
        image_dir.mkdir()
        image = b"\x89PNG\r\n\x1a\n" + b"native pi image"
        ident = "a" * 32
        image_path = image_dir / (ident + ".png")
        image_path.write_bytes(image)
        ctx = Context("pi", self.project, state, "/fixture/pi", {}, options={
            "_agw_attachment_files": [{"attachmentId": ident, "mimeType": "image/png", "path": str(image_path)}]
        })
        backend = Pi(ctx)
        outgoing = []

        async def begin_input():
            backend.prepared = False

        async def send(message):
            outgoing.append(message)

        async def records():
            yield {"type": "response", "id": "prompt", "success": True, "data": {"disposition": "handled"}}

        backend.begin_input = begin_input
        backend.send = send
        backend.records = records
        await backend.run("describe", lambda _event: asyncio.sleep(0), lambda _request: asyncio.sleep(0))
        self.assertEqual(outgoing[-1]["images"], [{"type": "image", "mimeType": "image/png", "data": base64.b64encode(image).decode()}])
        await backend.steer("clarify", ctx.options["_agw_attachment_files"])
        self.assertEqual(outgoing[-1]["type"], "steer")
        self.assertEqual(outgoing[-1]["images"][0]["data"], base64.b64encode(image).decode())
        with self.assertRaises(ValueError):
            backend._native_images([{"attachmentId": ident, "mimeType": "image/png", "path": str(self.base / "outside.png")}])

    async def test_git_diff_rejects_inherited_parent_repository(self):
        if not shutil.which("git"):
            self.skipTest("git is unavailable")
        parent = self.base / "repository"
        child = parent / "project"
        child.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(parent)], check=True)
        subprocess.run(["git", "-C", str(parent), "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "initial"], check=False)
        self.host.profile.root = child
        with self.assertRaises(ValueError):
            await self.invoke("gitDiffToRemote", {"cwd": str(child)})

    async def test_git_diff_rejects_local_filters_and_attributes(self):
        if not shutil.which("git"):
            self.skipTest("git is unavailable")
        repo = self.project / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        config_file = repo / ".git" / "config"
        config_file.write_text(config_file.read_text() + "\n[filter \"unsafe\"]\n\tclean = touch /tmp/not-allowed\n")
        self.host.profile.root = repo
        with self.assertRaisesRegex(ValueError, "filters"):
            await self.invoke("gitDiffToRemote", {"cwd": str(repo)})
        config_file.write_text("[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n\tlogallrefupdates = true\n")
        (repo / ".gitattributes").write_text("*.txt filter=unsafe\n")
        with self.assertRaisesRegex(ValueError, "attributes"):
            await self.invoke("gitDiffToRemote", {"cwd": str(repo)})

    async def test_git_diff_reads_only_a_validated_local_upstream(self):
        if not shutil.which("git"):
            self.skipTest("git is unavailable")
        repository = self.project / "git-project"
        origin = self.base / "synthetic-origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        repository.mkdir()
        subprocess.run(["git", "init", "-q", str(repository)], check=True)
        subprocess.run(["git", "-C", str(repository), "config", "user.name", "fixture"], check=True)
        subprocess.run(["git", "-C", str(repository), "config", "user.email", "fixture@example.invalid"], check=True)
        (repository / "base.txt").write_text("base")
        subprocess.run(["git", "-C", str(repository), "add", "base.txt"], check=True)
        subprocess.run(["git", "-C", str(repository), "commit", "-qm", "base"], check=True)
        subprocess.run(["git", "-C", str(repository), "branch", "-M", "main"], check=True)
        subprocess.run(["git", "-C", str(repository), "remote", "add", "origin", str(origin)], check=True)
        subprocess.run(["git", "-C", str(repository), "push", "-qu", "origin", "main"], check=True)
        (repository / "changed.txt").write_text("synthetic diff")
        subprocess.run(["git", "-C", str(repository), "add", "changed.txt"], check=True)
        self.host.profile.root = repository
        result = await self.invoke("gitDiffToRemote", {"cwd": str(repository)})
        self.assertIn("changed.txt", result["diff"])
        self.assertIn("synthetic diff", result["diff"])

    async def test_attachment_identity_pagination_owners_and_notifications(self):
        first = {"threadId": self.thread, "attachmentType": "issue", "identityKey": "fixture", "payload": {"number": 7}}
        created = await self.invoke("thread/attachment/add", first)
        self.assertEqual(created["outcome"], "created")
        self.assertEqual((await self.invoke("thread/attachment/add", first))["outcome"], "existing")
        self.assertEqual((await self.invoke("thread/attachment/list", {"threadId": self.thread}))['data'], [created["attachment"]])
        owners = await self.invoke("thread/attachmentOwner/list", {"attachmentType": "issue", "identityKey": "fixture"})
        self.assertEqual(owners["data"], [{"threadId": self.thread, "archived": False}])
        self.assertEqual(self.delivery.events[-1][1], "thread/attachment/updated")
        await self.invoke("thread/attachment/remove", {"threadId": self.thread, "attachmentType": "issue", "identityKey": "fixture"})
        self.assertEqual((await self.invoke("thread/attachment/list", {"threadId": self.thread}))['data'], [])

    async def test_fuzzy_search_sessions_skip_links_and_notify(self):
        (self.project / "alpha_file.txt").write_text("safe")
        (self.project / ".env").write_text("never read")
        (self.project / ".git").mkdir()
        (self.project / ".git" / "config").write_text("secret")
        (self.project / "linked.txt").symlink_to(self.project / "alpha_file.txt")
        found = await self.invoke("fuzzyFileSearch", {"roots": [str(self.project)], "query": "af", "cancellationToken": None})
        self.assertEqual([entry["path"] for entry in found["files"]], ["alpha_file.txt"])
        await self.invoke("fuzzyFileSearch/sessionStart", {"sessionId": "search-1", "roots": [str(self.project)]})
        await self.invoke("fuzzyFileSearch/sessionUpdate", {"sessionId": "search-1", "query": "af"})
        await asyncio.sleep(0.05)
        self.assertTrue(any(message.get("method") == "fuzzyFileSearch/sessionUpdated" for message in self.messages))
        await self.invoke("fuzzyFileSearch/sessionStop", {"sessionId": "search-1"})
        with self.assertRaises(ValueError):
            await self.invoke("fuzzyFileSearch/sessionUpdate", {"sessionId": "search-1", "query": "af"})

    async def test_mobile_scratch_skills_do_not_scan_project_or_leak_worker_home(self):
        from agw.locations import Locations
        self.host.workspace = Locations(self.host.profile, self.base / "scratch")
        relative = Path("Documents/Codex/2026-12-28/mobile")
        (self.base / "scratch" / relative).mkdir(parents=True)
        alias = str(self.project.parent / relative)
        result = await self.invoke("skills/list", {"cwds": [alias]})
        self.assertEqual(result, {"data": [{"cwd": alias, "skills": [], "errors": []}]})
        with self.assertRaises(ValueError):
            await self.invoke("skills/list", {"cwds": ["/etc"]})

    async def test_watch_waits_for_creation_and_replacement_without_following_links(self):
        parent = self.project / "future"
        path = parent / "file"
        watch = dict(watchId="later", path=str(path))
        self.assertEqual(await self.invoke("fs/watch", watch), {"path": str(path)})
        try:
            parent.mkdir()
            for action in ("create", "delete", "replace"):
                if action == "delete":
                    path.unlink()
                else:
                    path.write_text(action)
                async with asyncio.timeout(2):
                    while not self.messages:
                        await asyncio.sleep(.02)
                self.assertEqual(self.messages.pop()["params"]["changedPaths"], [str(path)])
            path.unlink()
            parent.rmdir()
            parent.symlink_to(self.base, target_is_directory=True)
            await asyncio.sleep(.35)
            self.assertEqual(self.messages, [])
            with self.assertRaises((OSError, ValueError)):
                await self.invoke("fs/watch", watch)
        finally:
            await self.invoke("fs/unwatch", watch)

    async def test_skills_and_watch_use_only_validated_workspace_paths(self):
        skill = self.project / "skills" / "fixture-skill" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: fixture-skill\ndescription: synthetic skill\n---\n")
        listed = await self.invoke("skills/list", {"cwds": [str(self.project)]})
        self.assertEqual(listed["data"][0]["skills"][0]["name"], "fixture-skill")
        await self.invoke("skills/extraRoots/set", {"extraRoots": [str(skill.parent)]})
        with self.assertRaises(ValueError):
            await self.invoke("skills/extraRoots/set", {"extraRoots": [str(self.project / ".git")]})

        watched = self.project / "watched.txt"
        watched.write_text("one")
        await self.invoke("fs/watch", {"watchId": "watch-1", "path": str(watched)})
        watched.write_text("two")
        async with asyncio.timeout(1):
            while not any(message.get("method") == "fs/changed" for message in self.messages):
                await asyncio.sleep(0.02)
        await self.invoke("fs/unwatch", {"watchId": "watch-1"})

    async def test_prepare_input_is_text_stable_and_resolves_only_uploaded_images(self):
        remote_file = self.remote("batch-3", "scan.png")
        await self.invoke("fs/createDirectory", {"path": str(Path(remote_file).parent)})
        data = b"\x89PNG\r\n\x1a\n" + b"fixture image bytes"
        await self.invoke("fs/writeFile", {"path": remote_file, "dataBase64": base64.b64encode(data).decode()})
        plain = {"input": [{"type": "text", "text": "hello"}]}
        self.assertIs(assets.prepare_input(self.host, {"id": self.thread}, plain), plain)

        params = {"input": [{"type": "text", "text": "describe"}, {"type": "localImage", "path": remote_file}], "clientUserMessageId": "client-1"}
        prepared = assets.prepare_input(self.host, {"id": self.thread}, params)
        self.assertEqual(prepared["input"], [{"type": "text", "text": "describe"}, {"type": "text", "text": "[Attached image]"}])
        self.assertEqual(len(prepared["_agw_attachment_files"]), 1)
        ref = prepared["_agw_attachment_files"][0]
        self.assertEqual(ref["mimeType"], "image/png")
        self.assertNotEqual(ref["path"], remote_file)
        self.assertEqual(Path(ref["path"]).read_bytes(), data)
        worker_state = self.gateway / "workers" / "synthetic-agent" / "threads" / "synthetic-account" / self.thread
        self.assertTrue(Path(ref["path"]).is_relative_to(worker_state))
        self.assertEqual(protocol.text_input(params), "describe\n[Attached image]")
        user_item = protocol.user_item(protocol.text_input(params), "client-image")
        self.assertNotIn(remote_file, json.dumps(user_item))

        with self.assertRaises(ValueError):
            assets.prepare_input(self.host, {"id": self.thread}, {"input": [{"type": "localImage", "path": str(self.base / "outside.png")}], "clientUserMessageId": "bad"})

    async def test_image_without_client_id_gets_stable_public_identity(self):
        remote_file = self.remote("batch-no-client", "scan.png")
        await self.invoke("fs/createDirectory", {"path": str(Path(remote_file).parent)})
        data = b"\x89PNG\r\n\x1a\n" + b"no client id"
        await self.invoke("fs/writeFile", {"path": remote_file, "dataBase64": base64.b64encode(data).decode()})
        prepared = assets.prepare_input(self.host, {"id": self.thread}, {"input": [{"type": "localImage", "path": remote_file}]})
        self.assertRegex(prepared["clientUserMessageId"], r"[a-f0-9]{32}")
        self.assertNotIn("_agw_attachment_client_id", prepared)
        self.assertEqual(protocol.text_input(prepared), "[Attached image]")

    async def test_disconnect_cleans_connection_and_host_searches(self):
        await self.invoke("fuzzyFileSearch/sessionStart", {"sessionId": "search-2", "roots": [str(self.project)]})
        assets.disconnect(self.host, self.conn)
        with self.assertRaises(ValueError):
            await self.invoke("fuzzyFileSearch/sessionUpdate", {"sessionId": "search-2", "query": "x"})
        await self.invoke("fuzzyFileSearch/sessionStart", {"sessionId": "search-3", "roots": [str(self.project)]})
        assets.disconnect(self.host, None)
        with self.assertRaises(ValueError):
            await self.invoke("fuzzyFileSearch/sessionUpdate", {"sessionId": "search-3", "query": "x"})


if __name__ == "__main__":
    unittest.main()
