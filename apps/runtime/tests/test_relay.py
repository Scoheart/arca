"""Loopback-only integration of the real service and Rust transport."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import WSMsgType, web

from agw import config, engine, protocol, service
from agw.config import Profile

if __package__:
    from . import mobile_scenario as mobile
    from .test_antigravity_local import GeminiStub
else:
    import mobile_scenario as mobile
    from test_antigravity_local import GeminiStub

BASE = Path(__file__).resolve().parents[1]
SCHEMAS = (
    BASE / "transport/target/vendor/codex/codex-rs/app-server-protocol/schema/json"
)
RELAY_PATH = "/backend-api/wham/remote/control/server"


class Relay:
    def __init__(self):
        self.sockets = {}
        self.queues = {}
        self.seq = {}
        self.enrollments = {}
        self.mismatched = set()

    async def enroll(self, request):
        body = await request.json()
        name = body["name"]
        self.enrollments.setdefault(name, []).append(
            {key: body.get(key) for key in ("app_server_version", "installation_id")}
        )
        suffix = "-changed" if name in self.mismatched else ""
        return web.json_response(
            dict(
                server_id="srv-" + name + suffix,
                environment_id="env-" + name + suffix,
                remote_control_token="mock-only",
                expires_at="2099-01-01T00:00:00Z",
            )
        )

    async def socket(self, request):
        name = request.headers["x-codex-server-id"].removeprefix("srv-")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets[name] = ws
        self.queues.setdefault(name, asyncio.Queue())
        try:
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    obj = json.loads(message.data)
                    if obj.get("type") == "server_message":
                        await self.queues[name].put(obj["message"])
        finally:
            if self.sockets.get(name) is ws:
                self.sockets.pop(name, None)
        return ws

    async def send(self, name, client, message):
        key = (name, client)
        seq = self.seq.get(key, 0) + 1
        self.seq[key] = seq
        await self.sockets[name].send_json(
            dict(type="client_message", client_id=client, seq_id=seq, message=message)
        )

    async def wait_socket(self, name):
        async with asyncio.timeout(30):
            while name not in self.sockets:
                await asyncio.sleep(0.05)


class MockTransport(service.Transport):
    def __init__(self, callback, port):
        super().__init__(callback)
        self.port = port

    async def call(self, op, host, **kwargs):
        if op == "start":
            op = "mockStart"
            kwargs["port"] = self.port
        return await super().call(op, host, **kwargs)


# Validate against the vendor's exported draft-07 schemas using the locked Ajv.
AJV = """
const fs = require('node:fs');
const Ajv = require(process.argv[1]);
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const ajv = new Ajv({strict:false, validateFormats:false, allErrors:true});
let errors=[];
for (const [file, value] of cases) {
 const schema=JSON.parse(fs.readFileSync(file,'utf8'));
 const check=ajv.compile(schema);
 if (!check(value)) errors.push([file.split('/').pop(),check.errors.slice(0,6).map(e=>[e.instancePath,e.keyword,e.params])]);
}
console.log(JSON.stringify(errors));
"""


class RelayCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="agw-relay-")
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name).resolve()
        self.patches = [
            patch.object(m, "HOME", home) for m in (service, engine, config)
        ]
        if os.environ.get("AGW_TEST_TRANSPORT"):
            self.patches.append(
                patch.object(
                    service, "BINARY", Path(os.environ["AGW_TEST_TRANSPORT"]).resolve()
                )
            )
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.home = home
        self.relay = Relay()
        app = web.Application()
        app.router.add_post(RELAY_PATH + "/enroll", self.relay.enroll)
        app.router.add_get(RELAY_PATH, self.relay.socket)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await self.site.start()
        port = self.site._server.sockets[0].getsockname()[1]
        profiles = {}
        for name in ("alpha", "beta"):
            root = home / name
            root.mkdir()
            profiles[name] = Profile(name, "echo", name, "", root, ("",), {})
        self.cfg = SimpleNamespace(
            profiles=profiles, enabled=set(profiles), limit=4, idle=600, approval=5
        )
        self.port = port
        self.env = {
            "HOME": str(home),
            "CODEX_HOME": str(home),
            "AGW_ALLOW_MOCK": "1",
            "PATH": os.environ["PATH"],
            "NO_PROXY": "127.0.0.1,localhost",
        }
        await self.start_service()
        self.buffers = {name: [] for name in profiles}
        self.cases = []

    async def start_service(self):
        self.svc = service.Service(self.cfg)
        self.svc.transport = MockTransport(self.svc.event, self.port)
        await self.svc.transport.start(self.env)
        try:
            for name in self.cfg.profiles:
                await self.svc.enable(name)
                await self.relay.wait_socket(name)
        except BaseException:
            await self.cleanup_service()
            raise

    async def cleanup_service(self):
        for key in list(self.svc.hosts):
            await self.svc.disable(key)
        await self.svc.transport.close()
        await self.runner.cleanup()

    async def asyncTearDown(self):
        await self.cleanup_service()

    async def receive(self, host, predicate):
        async with asyncio.timeout(20):
            while True:
                for msg in self.buffers[host]:
                    if predicate(msg):
                        return msg
                msg = await self.relay.queues[host].get()
                self.buffers[host].append(msg)

    def schema(self, path, value):
        self.cases.append((str(SCHEMAS / path), value))

    async def request(self, host, client, ident, method, params):
        await self.relay.send(
            host, client, dict(id=ident, method=method, params=params)
        )
        msg = await self.receive(host, lambda m: m.get("id") == ident)
        self.assertNotIn("error", msg, (method, msg.get("error")))
        return msg["result"]

    async def wait_connected(self, host):
        async with asyncio.timeout(10):
            while True:
                status = await self.svc.transport.call("status", host)
                if status["status"] == "connected":
                    self.svc.hosts[host].status = status
                    return status
                await asyncio.sleep(0.05)


class RelayTests(RelayCase):
    async def test_version_sync_preserves_enrollment(self):
        await self.wait_connected("alpha")
        version = protocol.COMPAT_VERSION
        self.assertEqual(
            self.relay.enrollments["alpha"][0]["app_server_version"], version
        )
        beta_count = len(self.relay.enrollments["beta"])
        before = await self.svc.transport.call("status", "alpha")
        result = await self.svc.control({"op": "sync-version", "host": "alpha"})
        self.assertEqual(result, {"synced": True, "version": version})
        after = await self.svc.transport.call("status", "alpha")
        self.assertEqual(before["environmentId"], after["environmentId"])
        self.assertEqual(before["installationId"], after["installationId"])
        alpha = self.relay.enrollments["alpha"]
        self.assertGreaterEqual(len(alpha), 2)
        self.assertEqual(alpha[0]["installation_id"], alpha[-1]["installation_id"])
        self.assertEqual(alpha[-1]["app_server_version"], version)
        self.assertEqual(len(self.relay.enrollments["beta"]), beta_count)
        init = await self.request(
            "alpha",
            "version-client",
            "version-init",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        self.assertEqual(init["userAgent"], "agent-gateway/" + version)

    async def test_version_sync_rejects_changed_enrollment(self):
        await self.wait_connected("alpha")
        before = await self.svc.transport.call("status", "alpha")
        beta_count = len(self.relay.enrollments["beta"])
        self.relay.mismatched.add("alpha")
        with self.assertRaises(RuntimeError):
            await self.svc.control({"op": "sync-version", "host": "alpha"})
        after = await self.svc.transport.call("status", "alpha")
        self.assertEqual(before["environmentId"], after["environmentId"])
        self.assertEqual(before["installationId"], after["installationId"])
        self.assertEqual(len(self.relay.enrollments["beta"]), beta_count)
        self.assertGreaterEqual(len(self.relay.enrollments["alpha"]), 2)
        await self.request(
            "beta",
            "other-client",
            "beta-init",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        await self.request("beta", "other-client", "beta-list", "thread/list", {})
        await self.request(
            "alpha",
            "version-client",
            "alpha-init",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        await self.request("alpha", "version-client", "alpha-list", "thread/list", {})

    async def test_version_sync_rejects_active_turn(self):
        await self.wait_connected("alpha")
        count = len(self.relay.enrollments["alpha"])
        self.svc.hosts["alpha"].active["synthetic"] = object()
        try:
            with self.assertRaises(RuntimeError):
                await self.svc.control({"op": "sync-version", "host": "alpha"})
        finally:
            self.svc.hosts["alpha"].active.pop("synthetic", None)
        self.assertEqual(len(self.relay.enrollments["alpha"]), count)

    @unittest.skipUnless(
        sys.platform == "darwin" and shutil.which("freehand"),
        "macOS and freehand required",
    )
    async def test_freehand_mobile_first_send(self):
        # A fresh mobile workspace selection precedes the first thread and turn.
        # All model traffic is confined to this loopback Responses stub.
        await self.svc.disable("alpha")
        async with asyncio.timeout(10):
            while "alpha" in self.relay.sockets:
                await asyncio.sleep(0.05)
        calls = []
        app = web.Application()

        async def responses(request):
            body = await request.json()
            calls.append(body.get("model"))
            item = {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": "synthetic reply",
                        "annotations": [],
                    }
                ],
            }
            events = [
                {"type": "response.output_text.delta", "delta": "synthetic reply"},
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_test",
                        "status": "completed",
                        "output": [item],
                        "usage": {
                            "input_tokens": 1,
                            "output_tokens": 1,
                            "total_tokens": 2,
                        },
                    },
                },
            ]
            return web.Response(
                text="".join("data: " + json.dumps(e) + "\n\n" for e in events)
                + "data: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app.router.add_post("/v1/responses", responses)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        root = self.home / "alpha"
        self.cfg.profiles["alpha"] = Profile(
            "alpha",
            "freehand",
            "alpha",
            shutil.which("freehand"),
            root,
            ("openai/gpt-6-luna",),
            {
                "provider": "openai-responses",
                "api_base": f"http://127.0.0.1:{port}/v1",
                "model_display_name": "GPT-6 Luna",
            },
        )
        original = Profile.context

        def context(profile, *args, **kwargs):
            ctx = original(profile, *args, **kwargs)
            if profile.kind == "freehand":
                for key in (
                    "HTTP_PROXY",
                    "HTTPS_PROXY",
                    "ALL_PROXY",
                    "http_proxy",
                    "https_proxy",
                    "all_proxy",
                ):
                    ctx.env.pop(key, None)
                # Exercise the Luna-facing protocol with a loopback-only native
                # worker. No Keychain access or production credential binding.
                ctx.options = dict(ctx.options)
                ctx.options["api_key_env"] = "OPENAI_API_KEY"
                ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
                ctx.prefix = (
                    *ctx.prefix[:2],
                    ctx.prefix[2]
                    + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))',
                )
            return ctx

        with patch.object(Profile, "context", context):
            await self.svc.enable("alpha")
            await self.relay.wait_socket("alpha")

            async def request(ident, method, params=None):
                result = await self.request(
                    "alpha", "mobile", ident, method, params or {}
                )
                schemas = {
                    "model/list": (None, "ModelListResponse"),
                    "modelProvider/list": (None, "ModelProviderListResponse"),
                    "config/read": (None, "ConfigReadResponse"),
                    "config/batchWrite": (
                        "ConfigBatchWriteParams",
                        "ConfigWriteResponse",
                    ),
                    "fs/createDirectory": (
                        "FsCreateDirectoryParams",
                        "FsCreateDirectoryResponse",
                    ),
                    "fs/getMetadata": (
                        "FsGetMetadataParams",
                        "FsGetMetadataResponse",
                    ),
                    "thread/start": ("ThreadStartParams", "ThreadStartResponse"),
                    "turn/start": ("TurnStartParams", "TurnStartResponse"),
                }
                if method in schemas:
                    request_schema, response_schema = schemas[method]
                    if request_schema:
                        self.schema("v2/" + request_schema + ".json", params or {})
                    self.schema("v2/" + response_schema + ".json", result)
                return result

            async def mobile_rpc(method, **params):
                return await request(
                    f"mobile-{len(self.buffers['alpha'])}", method, params
                )

            await mobile.select_model(mobile_rpc)
            cwd = await mobile.prepare_directory(
                mobile_rpc, root, leaf="synthetic-workspace"
            )
            day = cwd.parent
            await request(
                "mkdir-repeat",
                "fs/createDirectory",
                {"path": str(cwd), "recursive": True},
            )
            await self.relay.send(
                "alpha",
                "mobile",
                {
                    "id": "mkdir-conflict",
                    "method": "fs/createDirectory",
                    "params": {"path": str(cwd), "recursive": False},
                },
            )
            conflict = await self.receive(
                "alpha", lambda m: m.get("id") == "mkdir-conflict"
            )
            self.assertEqual(conflict["error"]["code"], -32603)
            self.assertIn("File exists", conflict["error"]["message"])
            await request("stat-conflict", "fs/getMetadata", {"path": str(cwd)})
            cwd = day / "synthetic-workspace-2"
            await request(
                "mkdir-next",
                "fs/createDirectory",
                {"path": str(cwd), "recursive": False},
            )
            self.assertTrue(cwd.is_dir())
            thread = await request("new", "thread/start", {"cwd": str(cwd)})
            key = thread["thread"]["id"]
            params = mobile.turn_params(
                key, "synthetic-message", "synthetic first message"
            )
            turn = await request("send", "turn/start", params)
            completed = await self.receive(
                "alpha", lambda m: m.get("method") == "turn/completed"
            )
            self.assertEqual(completed["params"]["turn"]["status"], "completed")
            replay = await request("retry", "turn/start", params)
            self.assertEqual(replay["turn"]["id"], turn["turn"]["id"])
            self.assertEqual(calls, ["openai/gpt-6-luna"])
            messages = self.buffers["alpha"]

            mobile.assert_reply(self, messages, key, turn["turn"]["id"])

            def index(predicate):
                return next(i for i, m in enumerate(messages) if predicate(m))

            self.assertLess(
                index(lambda m: m.get("id") == "new"),
                index(lambda m: m.get("method") == "thread/started"),
            )
            self.assertLess(
                index(lambda m: m.get("id") == "send"),
                index(lambda m: m.get("method") == "turn/started"),
            )
            self.assertTrue(
                any(
                    m.get("method") == "item/agentMessage/delta"
                    and m["params"].get("delta")
                    for m in messages
                )
            )
            await self.relay.sockets["alpha"].send_json(
                dict(type="client_closed", client_id="mobile")
            )
            async with asyncio.timeout(10):
                while any(k == "alpha" for k, _ in self.svc.connections):
                    await asyncio.sleep(0.05)
            await self.request(
                "alpha",
                "reconnected",
                "init-again",
                "initialize",
                {"clientInfo": {"name": "test", "version": "1"}},
            )
            resumed = await self.request(
                "alpha", "reconnected", "resume", "thread/resume", {"threadId": key}
            )
            self.assertEqual(resumed["thread"]["turns"][-1]["status"], "completed")
            self.assertEqual(len(calls), 1)
            self.assertNotIn("dummy-local-test", json.dumps(messages))
            validation = await asyncio.to_thread(
                subprocess.run,
                ["node", "-e", AJV, str(BASE / "sdk/node_modules/ajv")],
                input=json.dumps(self.cases),
                text=True,
                capture_output=True,
                timeout=30,
                check=True,
            )
            self.assertEqual(
                json.loads(validation.stdout), [], "Vendor schema mismatches"
            )

    @unittest.skipUnless(
        sys.platform in {"darwin", "linux"} and shutil.which("freehand"),
        "a supported platform and freehand required",
    )
    async def test_freehand_local_message(self):
        await self.svc.disable("alpha")
        async with asyncio.timeout(10):
            while "alpha" in self.relay.sockets:
                await asyncio.sleep(0.05)
        app = web.Application()

        async def chat(request):
            await request.json()
            chunk = {
                "model": "fake",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": "synthetic freehand reply"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
            return web.Response(
                text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n",
                content_type="text/event-stream",
            )

        app.router.add_post("/v1/chat/completions", chat)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.cfg.profiles["alpha"] = Profile(
            "alpha",
            "freehand",
            "alpha",
            shutil.which("freehand"),
            self.home / "alpha",
            ("",),
            {
                "provider": "openai-chat",
                "api_base": f"http://127.0.0.1:{port}/v1",
                "api_key_env": "OPENAI_API_KEY",
                "model": "fake",
            },
        )
        original = Profile.context

        def context(profile, *args, **kwargs):
            ctx = original(profile, *args, **kwargs)
            if profile.kind != "freehand":
                return ctx
            for key in (
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "ALL_PROXY",
                "http_proxy",
                "https_proxy",
                "all_proxy",
            ):
                ctx.env.pop(key, None)
            ctx.env["OPENAI_API_KEY"] = "dummy-local-test"
            if sys.platform == "linux":
                return ctx
            ctx.prefix = (
                *ctx.prefix[:2],
                ctx.prefix[2]
                + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))',
            )
            return ctx

        with patch.object(Profile, "context", context):
            await self.svc.enable("alpha")
            await self.relay.wait_socket("alpha")
            await self.request(
                "alpha",
                "freehand-client",
                "fh-init",
                "initialize",
                {"clientInfo": {"name": "local-test", "version": "1"}},
            )
            await self.request("alpha", "freehand-client", "fh-list", "thread/list", {})
            thread = await self.request(
                "alpha", "freehand-client", "fh-thread", "thread/start", {}
            )
            await self.request(
                "alpha",
                "freehand-client",
                "fh-turn",
                "turn/start",
                {
                    "threadId": thread["thread"]["id"],
                    "input": [{"type": "text", "text": "synthetic local test"}],
                },
            )
            completed = await self.receive(
                "alpha", lambda m: m.get("method") == "turn/completed"
            )
        self.assertEqual(completed["params"]["turn"]["status"], "completed")
        deltas = [
            m["params"]["delta"]
            for m in self.buffers["alpha"]
            if m.get("method") == "item/agentMessage/delta"
        ]
        self.assertIn("synthetic freehand reply", "".join(deltas))

    @unittest.skipUnless(
        sys.platform == "darwin" and shutil.which("agy"), "macOS and agy required"
    )
    async def test_antigravity_local_message(self):
        # The existing relay and Rust process use mockStart, which only targets
        # the loopback relay. The native child can reach only the Gemini stub port.
        await self.svc.disable("alpha")
        async with asyncio.timeout(10):
            while "alpha" in self.relay.sockets:
                await asyncio.sleep(0.05)
        root = self.home / "alpha"
        self.cfg.profiles["alpha"] = Profile(
            "alpha", "antigravity", "alpha", shutil.which("agy"), root, ("",), {}
        )
        stub = GeminiStub()
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", stub.generate)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        original = Profile.context

        def context(profile, *args, **kwargs):
            ctx = original(profile, *args, **kwargs)
            return stub.configure(ctx, port)

        with patch.object(Profile, "context", context):
            await self.svc.enable("alpha")
            await self.relay.wait_socket("alpha")

            async def mobile_rpc(method, **params):
                return await self.request(
                    "alpha",
                    "local-client",
                    f"local-{len(self.buffers['alpha'])}",
                    method,
                    params,
                )

            await mobile.select_model(mobile_rpc)
            # The phone derives its projectless workspace from the reported
            # home, which can differ from the external Documents/Codex alias.
            home = Path(
                (await mobile_rpc("command/exec", command=["sh", "-lc", "echo $HOME"]))[
                    "stdout"
                ].strip()
            )
            self.assertEqual(home, root)
            codex = home / "Documents" / "Codex"
            day = codex / "2026-12-20"
            path = day / "readonly-mobile"
            for directory in (codex, day, path):
                await mobile_rpc(
                    "fs/createDirectory",
                    path=str(directory),
                    recursive=directory == codex,
                )
                # Native clients may reserve an existing directory and then
                # recover from EEXIST by checking its metadata.
                ident = f"exists-{directory.name}"
                await self.relay.send(
                    "alpha",
                    "local-client",
                    {
                        "id": ident,
                        "method": "fs/createDirectory",
                        "params": {"path": str(directory), "recursive": False},
                    },
                )
                conflict = await self.receive("alpha", lambda m: m.get("id") == ident)
                self.assertEqual(conflict["error"]["code"], -32603)
                metadata = await mobile_rpc("fs/getMetadata", path=str(directory))
                self.assertTrue(metadata["isDirectory"])
                self.assertFalse(metadata["isSymlink"])
            # The previously supported parent-of-root alias reaches the same
            # scratch directory while the selected project remains untouched.
            alias = root.parent / "Documents" / "Codex" / day.name / path.name
            metadata = await mobile_rpc("fs/getMetadata", path=str(alias))
            self.assertTrue(metadata["isDirectory"])
            self.assertFalse(metadata["isSymlink"])
            self.assertEqual(list(root.iterdir()), [])
            thread = await mobile_rpc("thread/start", cwd=str(path))
            key = thread["thread"]["id"]
            turn = await mobile_rpc(
                "turn/start", **mobile.turn_params(key, "local", "synthetic local test")
            )
            completed = await self.receive(
                "alpha", lambda m: m.get("method") == "turn/completed"
            )
        self.assertEqual(completed["params"]["turn"]["status"], "completed")
        mobile.assert_reply(self, self.buffers["alpha"], key, turn["turn"]["id"])
        deltas = [
            m["params"]["delta"]
            for m in self.buffers["alpha"]
            if m.get("method") == "item/agentMessage/delta"
        ]
        self.assertIn("reply-marker-one", "".join(deltas))
        self.assertTrue(stub.requests)
        self.assertEqual(list(root.iterdir()), [])

    async def test_two_hosts_and_resume(self):
        threads = {}
        for host in ("alpha", "beta"):
            params = {"clientInfo": {"name": "test", "version": "1"}}
            self.schema("v1/InitializeParams.json", params)
            result = await self.request(host, "client", "init", "initialize", params)
            self.schema("v1/InitializeResponse.json", result)
            params = {}
            result = await self.request(host, "client", "start", "thread/start", params)
            self.schema("v2/ThreadStartParams.json", params)
            self.schema("v2/ThreadStartResponse.json", result)
            threads[host] = result["thread"]["id"]
        self.assertNotEqual(threads["alpha"], threads["beta"])
        for host in ("alpha", "beta"):
            params = {
                "threadId": threads[host],
                "input": [{"type": "text", "text": host + "-only"}],
            }
            result = await self.request(host, "client", "turn", "turn/start", params)
            self.schema("v2/TurnStartParams.json", params)
            self.schema("v2/TurnStartResponse.json", result)
            await self.receive(host, lambda m: m.get("method") == "turn/completed")
        for host in ("alpha", "beta"):
            messages = self.buffers[host]
            other = "beta" if host == "alpha" else "alpha"
            for method, schema in {
                "thread/started": "ThreadStartedNotification",
                "thread/status/changed": "ThreadStatusChangedNotification",
                "turn/started": "TurnStartedNotification",
                "item/started": "ItemStartedNotification",
                "item/completed": "ItemCompletedNotification",
                "item/agentMessage/delta": "AgentMessageDeltaNotification",
                "turn/completed": "TurnCompletedNotification",
            }.items():
                found = [m["params"] for m in messages if m.get("method") == method]
                self.assertTrue(found, method)
                for value in found:
                    self.schema("v2/" + schema + ".json", value)
            rendered = json.dumps(messages)
            self.assertIn(host + "-only", rendered)
            self.assertNotIn(other + "-only", rendered)
            self.assertNotIn(threads[other], rendered)
        # The relay closes the original client, then a new client reconnects.
        await self.relay.sockets["alpha"].send_json(
            dict(type="client_closed", client_id="client")
        )
        async with asyncio.timeout(10):
            while any(key == "alpha" for key, _ in self.svc.connections):
                await asyncio.sleep(0.05)
        await self.request(
            "alpha",
            "reconnected",
            "init2",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        params = {"threadId": threads["alpha"]}
        self.schema("v2/ThreadResumeParams.json", params)
        resumed = await self.request(
            "alpha", "reconnected", "resume", "thread/resume", params
        )
        self.schema("v2/ThreadResumeResponse.json", resumed)
        self.assertEqual(resumed["thread"]["id"], threads["alpha"])
        self.assertEqual(resumed["thread"]["turns"][-1]["status"], "completed")
        # A foreign thread cannot be read through the other host.
        await self.relay.send(
            "beta",
            "client",
            dict(
                id="foreign",
                method="thread/read",
                params={"threadId": threads["alpha"]},
            ),
        )
        foreign = await self.receive("beta", lambda m: m.get("id") == "foreign")
        self.assertIn("error", foreign)
        # Drop the actual relay WebSocket and wait for the Rust client to reconnect.
        old_socket = self.relay.sockets["alpha"]
        await old_socket.close()
        async with asyncio.timeout(60):
            while self.relay.sockets.get("alpha") in (None, old_socket):
                await asyncio.sleep(0.1)
        await self.request(
            "alpha",
            "after-drop",
            "init3",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        resumed = await self.request(
            "alpha",
            "after-drop",
            "resume3",
            "thread/resume",
            {"threadId": threads["alpha"]},
        )
        self.assertEqual(resumed["thread"]["turns"][-1]["status"], "completed")
        # Restart the real transport and service using the same temporary store.
        for key in list(self.svc.hosts):
            await self.svc.disable(key)
        await self.svc.transport.close()
        self.relay.sockets.clear()
        await self.start_service()
        await self.request(
            "alpha",
            "after-restart",
            "init4",
            "initialize",
            {"clientInfo": {"name": "test", "version": "1"}},
        )
        resumed = await self.request(
            "alpha",
            "after-restart",
            "resume4",
            "thread/resume",
            {"threadId": threads["alpha"]},
        )
        self.assertEqual(resumed["thread"]["turns"][-1]["status"], "completed")
        ajv = BASE / "sdk/node_modules/ajv"
        validation = await asyncio.to_thread(
            subprocess.run,
            ["node", "-e", AJV, str(ajv)],
            input=json.dumps(self.cases),
            text=True,
            capture_output=True,
            timeout=30,
            check=True,
        )
        errors = json.loads(validation.stdout)
        self.assertEqual(errors, [], "Vendor schema mismatches")


if __name__ == "__main__":
    unittest.main()
