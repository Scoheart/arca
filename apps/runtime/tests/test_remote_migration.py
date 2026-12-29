"""Real relay coverage for app-server filesystem and thread attachments."""

import base64
import importlib
import json
import shutil
import subprocess
import sys
import os
import unittest
from pathlib import Path

from agw import assets


def relay_case():
    try:
        module = importlib.import_module("tests.test_relay")
    except ModuleNotFoundError:
        module = importlib.import_module("test_relay")
    return module.RelayTests


class RemoteMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        relay = relay_case()
        self.harness = relay("test_version_sync_preserves_enrollment")
        await relay.asyncSetUp(self.harness)

    async def asyncTearDown(self):
        await type(self.harness).asyncTearDown(self.harness)

    async def test_real_connection_assets_goal_fork_search_and_delete(self):
        relay_module = sys.modules[type(self.harness).__module__]
        host, client = "alpha", "migration-client"
        init_params = {"clientInfo": {"name": "assets-loopback", "version": "1"}}
        await self.harness.request(
            host,
            client,
            "initialize",
            "initialize",
            init_params,
        )
        root = Path(self.harness.cfg.profiles[host].root)
        needle = root / "needle-search-fixture.txt"
        needle.write_text("synthetic search target")
        self.addCleanup(needle.unlink, missing_ok=True)

        start_params = {"cwd": str(root)}
        started = await self.harness.request(host, client, "thread", "thread/start", start_params)
        self.harness.schema("v2/ThreadStartParams.json", start_params)
        self.harness.schema("v2/ThreadStartResponse.json", started)
        thread_id = started["thread"]["id"]
        goal_params = {"threadId": thread_id, "origin": "user", "objective": "Inspect synthetic asset", "status": "active"}
        goal = await self.harness.request(
            host,
            client,
            "goal",
            "thread/goal/set",
            goal_params,
        )
        self.harness.schema("v2/ThreadGoalSetParams.json", goal_params)
        self.harness.schema("v2/ThreadGoalSetResponse.json", goal)
        self.assertEqual(goal["goal"]["objective"], "Inspect synthetic asset")

        staging = "/tmp/codex-remote-attachments/loopback-batch"
        mkdir_params = {"path": staging}
        mkdir_result = await self.harness.request(host, client, "mkdir", "fs/createDirectory", mkdir_params)
        self.harness.schema("v2/FsCreateDirectoryParams.json", mkdir_params)
        self.harness.schema("v2/FsCreateDirectoryResponse.json", mkdir_result)
        image = b"\x89PNG\r\n\x1a\n" + b"isolated relay image bytes"
        remote_file = staging + "/fixture.png"
        upload_params = {"path": remote_file, "dataBase64": base64.b64encode(image).decode("ascii")}
        upload_result = await self.harness.request(
            host,
            client,
            "upload",
            "fs/writeFile",
            upload_params,
        )
        self.harness.schema("v2/FsWriteFileParams.json", upload_params)
        self.harness.schema("v2/FsWriteFileResponse.json", upload_result)
        attachment_params = {"threadId": thread_id, "attachmentType": "image-fixture", "identityKey": "loopback-1", "payload": {"name": "synthetic"}}
        linked = await self.harness.request(
            host,
            client,
            "attachment-add",
            "thread/attachment/add",
            attachment_params,
        )
        self.harness.schema("v2/ThreadAttachmentAddParams.json", attachment_params)
        self.harness.schema("v2/ThreadAttachmentAddResponse.json", linked)
        self.assertEqual(linked["outcome"], "created")
        turn_params = {
            "threadId": thread_id,
            "clientUserMessageId": "loopback-image-turn",
            "input": [
                {"type": "text", "text": "Please inspect this fixture"},
                {"type": "localImage", "path": remote_file},
            ],
        }
        turn = await self.harness.request(
            host,
            client,
            "turn",
            "turn/start",
            turn_params,
        )
        self.harness.schema("v2/TurnStartParams.json", turn_params)
        self.harness.schema("v2/TurnStartResponse.json", turn)
        turn_id = turn["turn"]["id"]
        await self.harness.receive(host, lambda message: message.get("method") == "turn/completed" and message.get("params", {}).get("turn", {}).get("id") == turn_id)

        listed = await self.harness.request(host, client, "attachments", "thread/attachment/list", {"threadId": thread_id})
        self.assertEqual([row["id"] for row in listed["data"]], [linked["attachment"]["id"]])
        self.harness.schema("v2/ThreadAttachmentListResponse.json", listed)
        refs = assets._reference_files(
            self.harness.svc.hosts[host], thread_id, "loopback-image-turn"
        )
        self.assertEqual(len(refs), 1)
        self.assertEqual(Path(refs[0]["path"]).read_bytes(), image)

        fork_params = {"threadId": thread_id}
        fork = await self.harness.request(host, client, "fork", "thread/fork", fork_params)
        self.harness.schema("v2/ThreadForkParams.json", fork_params)
        self.harness.schema("v2/ThreadForkResponse.json", fork)
        fork_id = fork["thread"]["id"]
        fork_refs = assets._reference_files(
            self.harness.svc.hosts[host], fork_id, "loopback-image-turn"
        )
        self.assertEqual(len(fork_refs), 1)
        self.assertEqual(Path(fork_refs[0]["path"]).read_bytes(), image)
        search_params = {"roots": [str(root)], "query": "needle-search-fixture"}
        search = await self.harness.request(
            host,
            client,
            "search",
            "fuzzyFileSearch",
            search_params,
        )
        self.harness.schema("FuzzyFileSearchParams.json", search_params)
        self.harness.schema("FuzzyFileSearchResponse.json", search)
        self.assertTrue(any(row["path"] == needle.name for row in search["files"]))
        state = await self.harness.request(host, client, "read", "thread/read", {"threadId": fork_id, "includeTurns": True})
        self.harness.schema("v2/ThreadReadResponse.json", state)
        self.assertNotEqual(fork_id, thread_id)
        self.assertEqual(state["thread"]["turns"][-1]["status"], "completed")
        fork_messages = [item for turn_row in state["thread"]["turns"] for item in turn_row.get("items", []) if item.get("type") == "userMessage"]
        self.assertTrue(any(item.get("clientId") == "loopback-image-turn" for item in fork_messages))
        parent_state = await self.harness.request(host, client, "read-parent", "thread/read", {"threadId": thread_id, "includeTurns": True})
        self.assertEqual(parent_state["thread"]["turns"][-1]["id"], turn_id)
        public_messages = json.dumps(self.harness.buffers[host])
        self.assertNotIn(staging, public_messages)
        self.assertNotIn(str(Path(refs[0]["path"])), public_messages)

        await self.harness.request(host, client, "delete", "thread/delete", {"threadId": fork_id})
        self.assertEqual(assets._reference_files(self.harness.svc.hosts[host], fork_id, "loopback-image-turn"), [])
        if shutil.which("node"):
            self._validate_schemas(relay_module, relay_module.SCHEMAS, "transport")
            alternate = os.environ.get("AGW_CODEX_PROTOCOL_SCHEMA_DIR")
            if alternate:
                self._validate_schemas(relay_module, Path(alternate).resolve(), "configured app-server")

    def _validate_schemas(self, relay_module, schema_root, label):
        cases = []
        for filename, value in self.harness.cases:
            relative = Path(filename).relative_to(relay_module.SCHEMAS)
            path = Path(schema_root) / relative
            self.assertTrue(path.is_file(), f"{label} schema missing: {relative}")
            cases.append((str(path), value))
        validation = subprocess.run(
            ["node", "-e", relay_module.AJV, str(relay_module.BASE / "sdk/node_modules/ajv")],
            input=json.dumps(cases),
            text=True,
            capture_output=True,
            timeout=30,
            check=True,
        )
        self.assertEqual(json.loads(validation.stdout), [], f"{label} schema mismatches")
