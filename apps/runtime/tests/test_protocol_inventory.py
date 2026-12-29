"""Offline, fixed inventory checks for the Codex 0.177.4 request protocol."""

import hashlib
import asyncio
import json
import os
import subprocess
import unittest
from pathlib import Path
import tempfile
from types import SimpleNamespace

from agw import assets, compat, config, dispatch, host_ops, library, protocol, engine, session_ops
from agw.engine import Host
from agw import workspace
from unittest.mock import patch


ROOT = Path(__file__).parent
INVENTORY = json.loads((ROOT / "protocol_inventory.json").read_text())


def inventory_digest(key):
    payload = json.dumps(INVENTORY[key], separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def host_stub(**values):
    class Stub:
        pass

    host = Stub()
    for name, value in values.items():
        setattr(host, name, value)
    return host


class ProtocolInventoryTests(unittest.IsolatedAsyncioTestCase):
    def test_current_transport_schema_matches_recorded_inventory_exactly(self):
        schema = dispatch.schema_methods()
        recorded = set(INVENTORY["transport_schema_methods"])
        if not schema:
            self.skipTest("generated transport target is absent in a clean checkout")
        self.assertEqual(schema, recorded)

    def test_upstream_baseline_and_classifications_are_complete_and_disjoint(self):
        baseline = set(INVENTORY["upstream_0_177_4_methods"])
        classified = INVENTORY["classification"]
        buckets = [set(classified[name]) for name in (
            "real_or_partial", "compatibility_placeholder", "explicitly_rejected"
        )]
        self.assertEqual(len(INVENTORY["upstream_0_177_4_methods"]), len(baseline))
        self.assertEqual(set.union(*buckets), baseline)
        self.assertEqual(sum(map(len, buckets)), len(baseline))
        self.assertEqual(tuple(map(len, buckets)), (99, 36, 62))
        self.assertEqual(classified["unknown"], [])
        self.assertEqual(
            set(INVENTORY["client_request_json_schema_methods"]),
            baseline - set(INVENTORY["legacy_methods_missing_from_client_request_schema"]),
        )
        self.assertEqual(
            INVENTORY["legacy_methods_missing_from_client_request_schema"],
            ["getAuthStatus", "getConversationSummary", "gitDiffToRemote"],
        )
        self.assertEqual(
            set(INVENTORY["compatibility_extra_methods"]),
            set(protocol.NEUTRAL) - baseline,
        )
        self.assertEqual(
            set(INVENTORY["transport_only_methods"]),
            set(INVENTORY["transport_schema_methods"]) - baseline,
        )

    def test_inventory_classification_tracks_real_dispatch_branches(self):
        implemented = (
            set(dispatch.THREAD_METHODS)
            | set(workspace.METHODS)
            | set(assets.METHODS)
            | set(host_ops.METHODS)
            | set(library.METHODS)
            | set(session_ops.METHODS)
            | {
                "config/value/write", "config/batchWrite", "thread/list",
                "thread/loaded/list", "thread/start", "model/list",
                "collaborationMode/list", "modelProvider/list",
                "modelProvider/capabilities/read", "remoteControl/status/read",
                "environment/status", "environment/info", "project/list",
                "project/read", "initialize", "config/read",
                "server/diagnostics", "mock/experimentalMethod",
                "experimentalFeature/enablement/set",
            }
        )
        implemented -= {"thread/backgroundTerminals/terminate"}
        baseline = set(INVENTORY["upstream_0_177_4_methods"])
        self.assertEqual(
            set(INVENTORY["classification"]["real_or_partial"]),
            baseline & implemented - {
                "thread/backgroundTerminals/list",
                "thread/backgroundTerminals/clean",
                "thread/backgroundTerminals/terminate",
            },
        )
        self.assertEqual(
            set(INVENTORY["classification"]["compatibility_placeholder"]),
            baseline & (
                set(compat.PLACEHOLDERS)
                | {"thread/prediction/request"}
                | {
                    "thread/backgroundTerminals/list",
                    "thread/backgroundTerminals/clean",
                    "thread/backgroundTerminals/terminate",
                }
            ),
        )

    async def test_every_real_or_partial_method_reaches_live_host_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "gateway"
            with (
                patch.object(config, "HOME", home),
                patch.object(engine, "HOME", home),
                patch.dict(os.environ, {"AGW_HOME": str(home)}),
            ):
                cfg = config.Config(config.init())
                profile = cfg.profiles["echo-a"]
                host = Host(cfg, profile, "protocol-inventory", {}, engine.Echo)
                replies = []

                async def conn(message):
                    replies.append(message)

                try:
                    for index, method in enumerate(
                        INVENTORY["classification"]["real_or_partial"], 1
                    ):
                        remote_upload = str(
                            Path(tempfile.gettempdir())
                            / "codex-remote-attachments"
                            / f"inventory-{index}"
                        )
                        if method == "thread/start":
                            params = {}
                            thread_id = None
                            project_id = None
                        else:
                            thread = await host.request(conn, "thread/start", {})
                            thread_id = thread["thread"]["id"]
                            project_id = thread["thread"]["projectId"]
                            params = {"threadId": thread_id}

                        async def ensure_turn():
                            turn_result = await host.request(conn, "turn/start", {
                                "threadId": thread_id,
                                "clientUserMessageId": f"inventory-seed-{index}",
                                "input": [{"type": "text", "text": "offline probe"}],
                            })
                            async with asyncio.timeout(3):
                                while host.active:
                                    await asyncio.sleep(0.005)
                            return turn_result["turn"]

                        async def create_project():
                            created = await host.request(conn, "project/create", {
                                "name": f"Inventory {index}",
                                "roots": [{"path": str(profile.root)}],
                                "idempotencyKey": f"inventory-project-{index}",
                            })
                            return created["project"]["id"]

                        async def create_section():
                            created = await host.request(conn, "threadSection/create", {
                                "name": f"Inventory section {index}",
                            })
                            return created["section"]["id"]

                        async def spawn_command_process(process_id, *, tty=False):
                            command_request_id = 50_000 + index
                            task = asyncio.create_task(host.handle(conn, {
                                "id": command_request_id,
                                "method": "command/exec",
                                "params": {
                                    "processId": process_id,
                                    "command": ["cat"],
                                    "cwd": str(profile.root),
                                    "streamStdin": True,
                                    **({"tty": True, "size": {"rows": 20, "cols": 70}} if tty else {}),
                                },
                            }))
                            async with asyncio.timeout(2):
                                while (
                                    (id(conn), process_id) not in host_ops._state(host).processes
                                    or host_ops._state(host).processes[(id(conn), process_id)].get("starting")
                                ):
                                    await asyncio.sleep(0.001)
                            return task

                        async def control_request(method_name, control_params):
                            control_id = 60_000 + index
                            before_control = len(replies)
                            control_code = await host.handle(conn, {
                                "id": control_id, "method": method_name, "params": control_params,
                            })
                            control_reply = next(
                                row for row in replies[before_control:]
                                if row.get("id") == control_id
                            )
                            self.assertEqual(control_code, 0, (method_name, control_reply))
                            self.assertNotIn("error", control_reply, method_name)

                        turn_id = None
                        turn = None
                        command_task = None
                        process_id = None
                        if method in {
                            "thread/items/list", "thread/items/read", "thread/turns/list",
                            "thread/revert", "thread/search", "thread/search/stream",
                            "thread/searchOccurrences", "thread/timeline/list",
                            "thread/metadata/list", "getConversationSummary",
                        }:
                            turn = await ensure_turn()
                            turn_id = turn["id"]
                        if method == "project/read":
                            params = {"projectId": project_id}
                        elif method == "project/create":
                            params = {
                                "name": f"Inventory {index}",
                                "roots": [{"path": str(profile.root)}],
                                "idempotencyKey": f"inventory-project-{index}",
                            }
                        elif method == "project/import":
                            params = {
                                "name": f"Imported {index}",
                                "roots": [{"path": str(profile.root)}],
                                "threads": [thread_id],
                                "idempotencyKey": f"inventory-import-{index}",
                            }
                        elif method in {"project/update", "project/delete", "project/move"}:
                            selected_project = await create_project()
                            params = {"projectId": selected_project}
                            if method == "project/update":
                                params["name"] = f"Updated {index}"
                            elif method == "project/move":
                                params["beforeProjectId"] = project_id
                        elif method == "threadSection/create":
                            params = {"name": f"Section {index}"}
                        elif method in {"threadSection/update", "threadSection/delete"}:
                            params = {
                                "sectionId": await create_section(),
                                "name": f"Updated section {index}",
                            }
                        elif method == "thread/section/move":
                            params["sectionId"] = await create_section()
                        elif method == "thread/search":
                            params = {"searchTerm": "offline probe", "limit": 10}
                        elif method == "thread/search/stream":
                            params = {"searchTerm": "offline probe", "limit": 10}
                        elif method in {"thread/search/cancel", "thread/search/stream/cancel"}:
                            params = {"requestId": "no-running-search"}
                        elif method == "thread/searchOccurrences":
                            params = {"threadId": thread_id, "searchTerm": "offline"}
                        elif method in {"thread/timeline/list", "thread/metadata/list"}:
                            params = {"threadId": thread_id}
                            if method == "thread/metadata/list":
                                params["turnId"] = turn_id
                        elif method == "thread/metadata/update":
                            params = {"threadId": thread_id, "gitInfo": {"branch": "inventory"}}
                        elif method == "thread/readState/update":
                            params = {
                                "threadId": thread_id,
                                "expectedRevision": library.read_state(host, host.store.read(thread_id)[0])["revision"],
                                "operation": {"type": "read"},
                            }
                        elif method == "getConversationSummary":
                            params = {"conversationId": thread_id}
                        elif method == "turn/start":
                            params.update(
                                clientUserMessageId=f"inventory-{index}",
                                input=[{"type": "text", "text": "offline probe"}],
                            )
                        elif method == "command/exec":
                            params = {"cwd": str(profile.root), "command": ["pwd"]}
                        elif method == "command/exec/write":
                            process_id = f"inventory-command-{index}"
                            command_task = await spawn_command_process(process_id)
                            params = {"processId": process_id, "deltaBase64": "eA==", "closeStdin": True}
                        elif method == "command/exec/terminate":
                            process_id = f"inventory-command-{index}"
                            command_task = await spawn_command_process(process_id)
                            params = {"processId": process_id}
                        elif method == "command/exec/resize":
                            process_id = f"inventory-command-{index}"
                            command_task = await spawn_command_process(process_id, tty=True)
                            params = {"processId": process_id, "size": {"rows": 24, "cols": 90}}
                        elif method == "process/resizePty":
                            process_id = f"inventory-process-{index}"
                            await host.handle(conn, {
                                "id": 70_000 + index, "method": "process/spawn",
                                "params": {
                                    "processHandle": process_id, "command": ["cat"],
                                    "cwd": str(profile.root), "streamStdin": True,
                                    "tty": True, "size": {"rows": 20, "cols": 70},
                                },
                            })
                            params = {"processHandle": process_id, "size": {"rows": 24, "cols": 90}}
                        elif method == "gitDiffToRemote":
                            repository = profile.root / f"git-fixture-{index}"
                            remote = profile.root / f"git-remote-{index}.git"
                            repository.mkdir()
                            subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
                            subprocess.run(["git", "init", str(repository)], check=True, capture_output=True)
                            fixture_file = repository / "fixture.txt"
                            fixture_file.write_text("offline", encoding="utf-8")
                            git = ["git", "-C", str(repository)]
                            subprocess.run(git + ["config", "user.name", "Inventory"], check=True, capture_output=True)
                            subprocess.run(git + ["config", "user.email", "inventory@example.invalid"], check=True, capture_output=True)
                            subprocess.run(git + ["add", "fixture.txt"], check=True, capture_output=True)
                            subprocess.run(git + ["commit", "-m", "fixture"], check=True, capture_output=True)
                            subprocess.run(git + ["branch", "-M", "main"], check=True, capture_output=True)
                            subprocess.run(git + ["remote", "add", "origin", str(remote)], check=True, capture_output=True)
                            subprocess.run(git + ["push", "-u", "origin", "main"], check=True, capture_output=True)
                            params = {"cwd": str(repository)}
                        elif method in {"fs/createDirectory", "fs/createUniqueDirectory"}:
                            params["path"] = str(profile.root / f"inventory-{index}")
                        elif method == "fs/getMetadata":
                            params["path"] = str(profile.root)
                        elif method == "fs/readDirectory":
                            params["path"] = str(profile.root)
                        elif method == "fs/readFile":
                            readable = profile.root / "inventory-readable.txt"
                            readable.write_text("offline fixture", encoding="utf-8")
                            params["path"] = str(readable)
                        elif method == "fs/watch":
                            watched = profile.root / "inventory-watched.txt"
                            watched.write_text("offline fixture", encoding="utf-8")
                            params = {"watchId": f"inventory-watch-{index}", "path": str(watched)}
                        elif method == "fs/unwatch":
                            params = {"watchId": f"inventory-watch-{index}"}
                        elif method == "fs/writeFile":
                            params = {"path": remote_upload, "dataBase64": "eA=="}
                        elif method == "fs/remove":
                            params = {"path": remote_upload, "force": True}
                        elif method == "fs/copy":
                            await host.request(conn, "fs/writeFile", {
                                "path": remote_upload, "dataBase64": "eA==",
                            })
                            params = {
                                "sourcePath": remote_upload,
                                "destinationPath": remote_upload + "-copy",
                            }
                        elif method == "fuzzyFileSearch":
                            params = {"query": "inventory", "roots": [str(profile.root)]}
                        elif method == "fuzzyFileSearch/sessionStart":
                            params = {"sessionId": f"inventory-search-{index}", "roots": [str(profile.root)]}
                        elif method == "fuzzyFileSearch/sessionUpdate":
                            session_id = f"inventory-search-{index}"
                            await host.request(conn, "fuzzyFileSearch/sessionStart", {
                                "sessionId": session_id, "roots": [str(profile.root)],
                            })
                            params = {"sessionId": session_id, "query": "inventory"}
                        elif method == "fuzzyFileSearch/sessionStop":
                            params = {"sessionId": f"inventory-search-{index}"}
                        elif method == "config/value/write":
                            params = {"keyPath": "model", "value": profile.default}
                        elif method == "config/batchWrite":
                            params = {"edits": [{"keyPath": "model", "value": profile.default}]}
                        elif method == "experimentalFeature/enablement/set":
                            params = {"enablement": {}}
                        elif method == "mock/experimentalMethod":
                            params = {"value": "inventory"}
                        elif method == "skills/extraRoots/set":
                            params = {"extraRoots": []}
                        elif method == "review/start":
                            params = {"threadId": thread_id, "target": {"type": "uncommittedChanges"}}
                        elif method == "process/spawn":
                            params = {
                                "processHandle": f"inventory-process-{index}",
                                "command": ["pwd"], "cwd": str(profile.root),
                            }
                        elif method in {"process/writeStdin", "process/kill"}:
                            process_id = f"inventory-process-{index}"
                            await host.request(conn, "process/spawn", {
                                "processHandle": process_id, "command": ["cat"],
                                "cwd": str(profile.root), "streamStdin": True,
                            })
                            params = {"processHandle": process_id}
                            if method == "process/writeStdin":
                                params.update(deltaBase64="eA==", closeStdin=True)
                        elif method == "thread/name/set":
                            params["name"] = "protocol inventory"
                        elif method == "thread/settings/update":
                            params = {"threadId": thread_id, "model": profile.default}
                        elif method == "turn/settings/update":
                            params = {"threadId": thread_id, "turnId": "inactive-turn"}
                        elif method == "thread/goal/set":
                            params.update(origin="user", objective="inventory goal")
                        elif method == "thread/goal/clear":
                            params["origin"] = "user"
                        elif method == "thread/fork":
                            params["cwd"] = str(profile.root)
                        elif method == "thread/revert":
                            params["beforeTurnId"] = turn_id
                        elif method == "thread/shellCommand":
                            params.update(command="pwd", cwd=str(profile.root))
                        elif method == "thread/attachment/add":
                            params.update(
                                attachmentType="inventory", identityKey=f"item-{index}",
                                payload={"ok": True},
                            )
                        elif method in {"thread/attachment/remove", "thread/attachment/list"}:
                            params.update(
                                attachmentType="inventory", identityKey=f"item-{index}",
                            )
                        elif method == "thread/attachmentOwner/list":
                            params.update(attachmentType="inventory", identityKey=f"item-{index}")
                        elif method == "thread/items/read":
                            items = host.store.turns(thread_id)[-1]["items"]
                            params.update(
                                turnId=turn_id, itemIds=[items[0]["id"]]
                            )
                        elif method == "thread/items/list":
                            params["turnId"] = turn_id
                        elif method == "thread/queue/add":
                            params.update(
                                clientUserMessageId=f"inventory-{index}",
                                input=[{"type": "text", "text": "queued probe"}],
                            )
                        elif method.startswith("thread/queue/"):
                            queued = await host.request(
                                conn,
                                "thread/queue/add",
                                {
                                    "threadId": thread_id,
                                    "clientUserMessageId": f"queue-seed-{index}",
                                    "input": [{"type": "text", "text": "queued probe"}],
                                },
                            )
                            queued_id = queued["queuedSubmission"]["id"]
                            if method == "thread/queue/update":
                                params.update(
                                    queuedSubmissionId=queued_id,
                                    input=[{"type": "text", "text": "updated probe"}],
                                )
                            elif method == "thread/queue/delete":
                                params["queuedSubmissionId"] = queued_id
                            elif method == "thread/queue/reorder":
                                params["queuedSubmissionIds"] = [queued_id]
                            elif method == "thread/queue/start":
                                params["queuedSubmissionId"] = queued_id
                        elif method == "turn/interrupt":
                            params["turnId"] = "inactive-turn"
                        elif method == "turn/steer":
                            params.update(
                                turnId="inactive-turn",
                                input=[{"type": "text", "text": "steer probe"}],
                            )
                        before = len(replies)
                        await host.handle(
                            conn, {"id": index, "method": method, "params": params}
                        )
                        response = next(message for message in replies[before:] if message.get("id") == index)
                        if method in {"turn/interrupt", "turn/steer"}:
                            self.assertEqual(response.get("error", {}).get("code"), -32602, method)
                        else:
                            self.assertNotIn("error", response, method)
                        if method == "command/exec/resize":
                            await control_request("command/exec/write", {
                                "processId": process_id, "closeStdin": True,
                            })
                        elif method == "process/resizePty":
                            await control_request("process/writeStdin", {
                                "processHandle": process_id, "closeStdin": True,
                            })
                        if command_task is not None:
                            await asyncio.wait_for(command_task, 3)
                        if host.active:
                            async with asyncio.timeout(3):
                                while host.active:
                                    await asyncio.sleep(0.005)
                finally:
                    await host.close()

    async def test_every_explicit_rejection_uses_real_dispatch_and_safe_error(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        host = host_stub(
            profile=SimpleNamespace(root=root), status={}, default_effort=None, closed=False
        )
        host.notify = lambda *args, **kwargs: None
        host.disconnect = lambda *args, **kwargs: None

        async def route(_conn, method, params, delivery):
            return await Host.dispatch(host, _conn, method, params, delivery)

        host.dispatch = route
        responses = []

        async def reply(message):
            responses.append(message)

        methods = [
            *INVENTORY["classification"]["explicitly_rejected"],
            *INVENTORY["transport_only_methods"],
        ]
        for index, method in enumerate(methods):
            before = len(responses)
            params = {}
            if method in {"command/exec/write", "command/exec/terminate"}:
                params["processId"] = "absent-process"
            code = await dispatch.handle(
                host, reply, {"id": index, "method": method, "params": params}
            )
            expected_code = -32601
            self.assertEqual(code, expected_code, method)
            self.assertEqual(len(responses), before + 1, method)
            response = responses[-1]
            self.assertEqual(response["id"], index)
            self.assertEqual(response["error"]["code"], expected_code, method)
            if expected_code == -32601:
                self.assertEqual(
                    response["error"]["message"],
                    f"{dispatch.method_name(method)}: Method not supported by this host",
                )
            else:
                self.assertEqual(
                    response["error"]["message"],
                    f"{dispatch.method_name(method)}: Invalid or out-of-scope request",
                )
            self.assertNotIn("result", response)

    async def test_unknown_request_is_rejected_without_echo_or_dispatch_side_effect(self):
        notifications = []
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        host = host_stub(
            profile=SimpleNamespace(root=root), status={}, default_effort=None, closed=False,
        )
        host.notify = lambda *args, **kwargs: notifications.append((args, kwargs))
        host.disconnect = lambda *args, **kwargs: None
        host.dispatch = lambda conn, method, params, delivery: Host.dispatch(
            host, conn, method, params, delivery
        )
        host.notify = lambda *args, **kwargs: None
        responses = []

        async def reply(message):
            responses.append(message)

        await dispatch.handle(host, reply, {"id": "unknown", "method": "future/privateMethod", "params": {"secret": "never-echo"}})
        self.assertEqual(responses[0]["error"]["code"], -32601)
        self.assertEqual(responses[0]["error"]["message"], "unknown: Method not supported by this host")
        self.assertNotIn("never-echo", json.dumps(responses))
        self.assertEqual(notifications, [])

    async def test_compatibility_placeholders_keep_fixed_dispatch_responses(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        profile = SimpleNamespace(root=root)
        host = host_stub(profile=profile, status={}, default_effort=None, closed=False)
        host.notify = lambda *args, **kwargs: None
        host.disconnect = lambda *args, **kwargs: None
        host.dispatch = lambda conn, method, params, delivery: Host.dispatch(
            host, conn, method, params, delivery
        )
        for index, (method, expected) in enumerate(INVENTORY["compatibility_responses"].items()):
            responses = []

            async def reply(message):
                responses.append(message)

            code = await dispatch.handle(host, reply, {"id": index, "method": method})
            self.assertEqual(code, 0, method)
            self.assertEqual(responses, [{"id": index, "result": expected}], method)

    def test_server_request_notification_and_client_notification_inventories(self):
        self.assertEqual(len(INVENTORY["server_request_methods"]), 10)
        self.assertEqual(len(INVENTORY["server_notification_methods"]), 90)
        self.assertEqual(INVENTORY["client_notification_methods"], ["initialized"])
        self.assertEqual(len(set(INVENTORY["server_request_methods"])), 10)
        self.assertEqual(len(set(INVENTORY["server_notification_methods"])), 90)
        server_methods = set(INVENTORY["server_notification_methods"])
        extensions = set(INVENTORY["gateway_extension_notifications"])
        self.assertTrue(set(INVENTORY["gateway_emitted_notifications"]) <= server_methods | extensions)
        self.assertEqual(extensions, set())
        self.assertIn("command/exec/outputDelta", server_methods)
        self.assertIn("serverRequest/resolved", server_methods)
        self.assertEqual(len(INVENTORY["gateway_emitted_notifications"]), 31)
        self.assertEqual(
            INVENTORY["gateway_emitted_server_requests"],
            ["item/commandExecution/requestApproval"],
        )
        self.assertEqual(
            INVENTORY["server_notification_ts_only_methods"],
            ["rawResponse/completed", "rawResponseItem/completed"],
        )
        self.assertEqual(
            set(INVENTORY["server_notification_json_schema_methods"]),
            server_methods - set(INVENTORY["server_notification_ts_only_methods"]),
        )

    def test_phone_and_approval_message_contracts_keep_required_fields(self):
        phone = INVENTORY["phone_notification_contracts"]
        self.assertEqual(
            phone["turn/started"]["params_required"], ["threadId", "turn"]
        )
        self.assertEqual(
            phone["item/started"]["params_required"],
            ["item", "startedAtMs", "threadId", "turnId"],
        )
        self.assertEqual(
            phone["item/agentMessage/delta"]["params_required"],
            ["delta", "itemId", "threadId", "turnId"],
        )
        approvals = INVENTORY["approval_request_contracts"]
        command = approvals["item/commandExecution/requestApproval"]
        self.assertEqual(command["required_envelope"], ["id", "method", "params"])
        self.assertEqual(
            command["params_required"], ["itemId", "startedAtMs", "threadId", "turnId"]
        )
        self.assertIn("command", command["params_fields"])
        self.assertIn("reason", command["params_fields"])
        self.assertEqual(
            approvals["item/fileChange/requestApproval"]["params_required"],
            ["itemId", "startedAtMs", "threadId", "turnId"],
        )
        self.assertEqual(
            approvals["item/tool/requestUserInput"]["params_required"],
            ["isBlocking", "itemId", "questions", "threadId", "turnId"],
        )

    def test_protocol_arrays_match_frozen_0_177_4_snapshot_digests(self):
        self.assertEqual(
            inventory_digest("upstream_0_177_4_methods"),
            "1f8990785428e565469c10160ddfcf3dd9dbd83988698b02df5af410ad783e10",
        )
        self.assertEqual(
            inventory_digest("server_request_methods"),
            "431303a70ed06354c2b8ad5b0b56d6f00f5eb99940b0da2f8364e261e76dbeae",
        )
        self.assertEqual(
            inventory_digest("server_notification_methods"),
            "2bf565164fddf6738bb5f81d8f27f9b1ff48e6213c2fd0e748ca758bd80f0b77",
        )
        self.assertEqual(
            inventory_digest("client_notification_methods"),
            "fee17070d6c8044cf0ffacfffc39e31f6765ca652682a50286174e41340d9389",
        )
        self.assertEqual(
            inventory_digest("client_request_json_schema_methods"),
            "5e6f36b7a50e49cb6953c2bb1542c4601dd05368183574562d6bfe2d52531522",
        )
        self.assertEqual(
            inventory_digest("transport_schema_methods"),
            "84a8f72ad663c1e22b68ae5cfd2e7f0984d782a3669765e39444be807fc4951e",
        )
        self.assertEqual(
            inventory_digest("server_notification_json_schema_methods"),
            "b9cbcc0a14b39dc7e9c529073355820cc967998f2efd8143aaade3f3d29bd471",
        )
        self.assertEqual(
            inventory_digest("gateway_emitted_notifications"),
            "8c61bb7b6dc64990dec6e774c25549c46dd0d03d66db5b29580ac4ae97874a9e",
        )


if __name__ == "__main__":
    unittest.main()
