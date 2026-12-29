"""Desktop protocol over real Rust transport and loopback WebSocket, with Pi RPC fixtures."""

import asyncio
import base64
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from agw.cli_backends import Pi
from agw.config import Profile

if __package__:
    from . import test_relay as relay, mobile_scenario as mobile
else:
    import test_relay as relay
    import mobile_scenario as mobile


LOCAL = "windows/mistral-5-nano"
ASTRA = "scoheart-ai-gateway/openai/gpt-6.3-astra"
PRIVATE = "desktop-private-marker"


class FixturePi(Pi):
    """Mock just the subprocess pipe, keeping the Pi RPC parser and turn loop."""

    async def start(self, args, **kwargs):
        self.sent = []
        self.argv = args

    async def send(self, obj):
        self.sent.append(obj)

    async def records(self):
        yield dict(type="response", id="state", success=True,
                   data={"sessionFile": "probe", "model": {"contextWindow": 262144}})
        yield dict(type="response", id="prompt", success=True)

        def update(kind, **props):
            return dict(type="message_update", assistantMessageEvent=dict(type=kind, **props))

        yield update("thinking_delta", redacted=True, delta=PRIVATE)
        yield update("thinking_delta", contentIndex=0, partial={"content": [{"redacted": True}]}, delta=PRIVATE)
        yield update("thinking_delta", delta="first ", thinkingSignature=PRIVATE)
        yield update("thinking_delta", delta="summary")
        if self.sent[1]["message"] == "tool-cards":
            for key, name in [("a", "mcp__omni__invoke_tool"), ("b", "codemode"),
                              ("c", "mcp__omni__discover_tools")]:
                yield dict(type="tool_execution_start", toolCallId=key, toolName=name,
                           args={"private": PRIVATE})
                yield dict(type="tool_execution_update", toolCallId=key, partialResult="partial")
                text = "MCP upstream rate limited (HTTP 429)" if key == "a" else "ok"
                yield dict(type="tool_execution_end", toolCallId=key, durationMs=15,
                           result={"content": [{"type": "text", "text": text}], "isError": key == "a"})
            yield update("text_delta", delta="answer")
            yield dict(type="agent_settled")
            yield dict(type="response", id="final-state", success=True, data={"sessionFile": "probe"})
            return
        if self.sent[1]["message"] == "wait":
            await asyncio.Event().wait()
        if self.sent[1]["message"] == "ask":
            yield dict(type="extension_ui_request", method="confirm", id="confirm-test",
                       title="Request a test action", message="Approve once?")
            decision = self.sent[-1].get("confirmed")
            yield update("text_delta", delta="declined" if decision is False else "unauthorized")
            yield dict(type="agent_settled")
            yield dict(type="response", id="final-state", success=True, data={"sessionFile": "probe"})
            return
        yield update("thinking_end", content="first summary")
        yield dict(type="tool_execution_start", toolCallId="t", toolName="bash",
                   args={"command": "pwd"})
        yield dict(type="tool_execution_update", toolCallId="t", partialResult="partial")
        yield dict(type="tool_execution_end", toolCallId="t", result="done")
        yield update("thinking_delta", delta="after tool")
        yield update("text_delta", delta="Hello")
        yield dict(type="message_end", message={"role": "assistant",
                   "usage": dict(input=17, cacheRead=143655, output=310, reasoning=173, totalTokens=143982)})
        yield dict(type="agent_settled")
        yield dict(type="response", id="final-state", success=True, data={"sessionFile": "probe"})


class DesktopRelayTests(relay.RelayCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        if sys.platform == "linux":
            # No Pi worker on Linux. The fixture mocks its RPC pipe; fail closed
            # if a test unexpectedly attempts a real process launch.
            self.enterContext(patch.object(relay.config, "sandbox", return_value=("/usr/bin/false",)))
        await self.svc.disable("alpha")
        async with asyncio.timeout(10):
            while "alpha" in self.relay.sockets:
                await asyncio.sleep(0.02)
        self.cfg.profiles["alpha"] = Profile(
            "alpha", "pi", "alpha", sys.executable, self.home / "alpha",
            (LOCAL, "scoheart-ai-gateway/openai/gpt-6-luna",
             "scoheart-ai-gateway/openai/gpt-6.1-terra", ASTRA),
            {"live_reasoning": True, "model_capabilities": {
                ASTRA: {"efforts": ["medium", "high"], "default_effort": "medium"}
            }},
        )
        await self.svc.enable("alpha")
        await self.relay.wait_socket("alpha")
        self.host = self.svc.hosts["alpha"]
        self.host.factory = FixturePi
        self.client = "desktop"
        self.seq = 0
        await self.initialize()

    async def initialize(self):
        await self.rpc("initialize", "Initialize",
                       clientInfo={"name": "desktop", "version": "1"},
                       capabilities={"experimentalApi": True})

    async def rpc(self, method, schema=None, **params):
        self.seq += 1
        result = await self.request("alpha", self.client, f"rpc-{self.seq}", method, params)
        if schema:
            version = "v1/" if schema == "Initialize" else "v2/"
            self.schema(version + schema + "Params.json", params)
            self.schema(version + schema + "Response.json", result)
        return result

    async def reject(self, method, **params):
        self.seq += 1
        ident = f"reject-{self.seq}"
        await self.relay.send("alpha", self.client, dict(id=ident, method=method, params=params))
        reply = await self.receive("alpha", lambda m: m.get("id") == ident)
        self.assertIn("error", reply)
        self.assertNotIn(PRIVATE, json.dumps(reply))
        if params.get("ephemeral") is True:
            self.assertIn("Temporary threads", reply["error"]["message"])

    async def validate_schema(self):
        result = await asyncio.to_thread(
            subprocess.run, ["node", "-e", relay.AJV, str(relay.BASE / "sdk/node_modules/ajv")],
            input=json.dumps(self.cases), text=True, capture_output=True, timeout=30, check=True,
        )
        self.assertEqual(json.loads(result.stdout), [])

    async def test_pi_native_tool_cards_and_history(self):
        key = (await self.rpc("thread/start", "ThreadStart", model=LOCAL))["thread"]["id"]
        await self.rpc("turn/start", "TurnStart", **mobile.turn_params(key, "cards", "tool-cards"))
        done = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        self.assertEqual(done["params"]["turn"]["status"], "completed")
        cards = []
        for msg in self.buffers["alpha"]:
            method = msg.get("method")
            self.assertNotEqual(method, "item/commandExecution/outputDelta")
            if method in ("item/started", "item/completed"):
                schema = "ItemStarted" if method == "item/started" else "ItemCompleted"
                self.schema("v2/" + schema + "Notification.json", msg["params"])
                if method == "item/completed":
                    cards.append(msg["params"]["item"])
        self.assertNotIn(PRIVATE, json.dumps(self.buffers["alpha"]))
        tools = [x for x in cards if x["type"] in ("mcpToolCall", "dynamicToolCall")]
        self.assertEqual([x["status"] for x in tools], ["failed", "completed", "completed"])
        failed, code, success = tools
        self.assertEqual((failed["server"], failed["tool"]), ("omni", "invoke_tool"))
        self.assertIn("429", failed["error"]["message"])
        self.assertTrue(code["success"])
        self.assertEqual(code["contentItems"], [{"type": "inputText", "text": "ok"}])
        self.assertEqual(success["result"]["content"], [{"type": "text", "text": "ok"}])
        history = (await self.rpc("thread/read", "ThreadRead", threadId=key, includeTurns=True))["thread"]
        self.assertEqual([i for i in history["turns"][0]["items"] if "tool" in i], tools)
        await self.validate_schema()

    async def test_mobile_reopens_desktop_pin(self):
        pin = "01984de2-8f74-7c91-a3b2-5c5e937cf318"
        path = Path.home() / "Documents/Codex/2026-12-28/projectless"
        cwd = (await self.rpc("fs/createUniqueDirectory", path=str(path)))["path"]
        start = await self.rpc("thread/start", "ThreadStart", model=LOCAL, cwd=cwd,
                               historyMode="paginated")
        key = start["thread"]["id"]
        await self.rpc("thread/section/move", "ThreadSectionMove", threadId=key, sectionId=pin)
        self.client = "mobile"
        await self.rpc("initialize", "Initialize", clientInfo={"name": "mobile", "version": "1"})
        for options in (dict(sectionId=pin, sortKey="section_position", sortDirection="asc", modelProviders=[]),
                        dict(sourceKinds=["appServer"], sortKey="updated_at", sortDirection="desc"),
                        dict(projectId=None)):
            page = await self.rpc("thread/list", "ThreadList", **options)
            self.assertEqual([t["id"] for t in page["data"]], [key])
            row = page["data"][0]
            self.assertIsNone(row["projectId"])
            self.assertEqual(row["threadSource"], "user")
            self.assertIsNone(row["attachedToThreadId"])
            self.assertEqual(row["section"]["id"], pin)
        for options in (dict(sourceKinds=["subAgent"]), dict(attachedToThreadId=key), dict(sectionId=None)):
            result = await self.rpc("thread/list", "ThreadList", **options)
            self.assertEqual(result["data"], [])
        reopened = await self.rpc("thread/read", "ThreadRead", threadId=key, includeTurns=True)
        self.assertEqual(reopened["thread"]["id"], key)
        self.assertIsNone(reopened["thread"]["projectId"])
        self.assertEqual(reopened["thread"]["section"]["id"], pin)
        await self.validate_schema()

    async def test_desktop_startup_flags_and_repository_probes(self):
        settings = await self.rpc("config/read", "ConfigRead")
        self.assertFalse(settings["config"]["features"]["local_thread_store_compression"])
        self.assertTrue(settings["config"]["desktop"]["show-context-window-usage"])
        reply = await self.rpc("experimentalFeature/enablement/set",
                               "ExperimentalFeatureEnablementSet",
                               enablement={"remote_plugin": True, "memories": False})
        self.assertEqual(reply, {"enablement": {}})
        cwd = self.host.profile.root
        subprocess.run(["git", "init", "-q", str(cwd)], check=True)
        for handle, args in (
            ("simple", ["--show-toplevel"]),
            ("combined", ["--path-format=absolute", "--show-toplevel", "--git-common-dir"]),
        ):
            command = ["git", "-c", "safe.bareRepository=explicit", "-c", "core.hooksPath=/dev/null",
                       "-c", "core.fsmonitor=", "rev-parse", *args]
            expected = subprocess.check_output(["git", "rev-parse", *args], cwd=cwd)
            self.assertEqual(await self.rpc(
                "process/spawn", processHandle=handle, command=command, cwd=str(cwd),
                env={"LC_MESSAGES": "C", "LANGUAGE": "C", "GIT_TERMINAL_PROMPT": "0",
                     "GIT_OPTIONAL_LOCKS": "0"}, streamStdin=True, streamStdoutStderr=True,
                timeoutMs=59000, outputBytesCap=1048576), {})
            def matches(msg):
                return msg.get("params", {}).get("processHandle") == handle
            delta = await self.receive("alpha", lambda m: matches(m) and m.get("method") == "process/outputDelta")
            exited = await self.receive("alpha", lambda m: matches(m) and m.get("method") == "process/exited")
            self.schema("v2/ProcessOutputDeltaNotification.json", delta["params"])
            self.schema("v2/ProcessExitedNotification.json", exited["params"])
            self.assertEqual(base64.b64decode(delta["params"]["deltaBase64"]), expected)
            self.assertEqual(exited["params"]["stdout"], "")
            self.assertEqual(exited["params"]["exitCode"], 0)
        await self.validate_schema()

    async def test_pi_sidebar_pin_and_unpin(self):
        pin = "01984de2-8f74-7c91-a3b2-5c5e937cf318"
        key = (await self.rpc("thread/start", "ThreadStart", model=LOCAL))["thread"]["id"]
        sections = await self.rpc("threadSection/list", "ThreadSectionList")
        self.assertEqual(sum(s["id"] == pin for s in sections["data"]), 1)
        for destination in (pin, None):
            params = dict(threadId=key, sectionId=destination)
            self.assertEqual(await self.rpc("thread/section/move", "ThreadSectionMove", **params), {})
            notice = await self.receive("alpha", lambda m: m.get("method") == "thread/section/changed")
            self.buffers["alpha"].remove(notice)
            self.schema("v2/ThreadSectionChangedNotification.json", notice["params"])
            self.assertEqual(notice["params"], params)
            result = await self.rpc("thread/list", "ThreadList", sectionId=pin,
                                    sortKey="section_position", sourceKinds=["appServer"],
                                    useStateDbOnly=True)
            self.assertEqual([row["id"] for row in result["data"]], [key] if destination else [])
        await self.validate_schema()


    async def test_desktop_first_message_tool_stream_retry_resume(self):
        await self.rpc("config/read", "ConfigRead")
        models = (await self.rpc("model/list", "ModelList"))["data"]
        self.assertEqual([x["id"] for x in models], list(self.host.profile.models))
        self.assertEqual([x["id"] for x in models if x["isDefault"]], [LOCAL])
        self.assertIn("high", [x["reasoningEffort"] for x in models[-1]["supportedReasoningEfforts"]])
        path = Path.home() / "Documents/Codex/2026-12-28/desktop"
        cwd = (await self.rpc("fs/createUniqueDirectory", path=str(path)))["path"]
        self.assertTrue((await self.rpc("fs/getMetadata", "FsGetMetadata", path=cwd))["isDirectory"])
        started = await self.rpc(
            "thread/start", "ThreadStart", cwd=cwd, model=ASTRA,
            config={"model_reasoning_effort": "high"}, approvalPolicy="never",
            sandbox="danger-full-access", ephemeral=None, baseInstructions=PRIVATE,
            dynamicTools=[{"type": "function", "name": "desktop_probe", "description": PRIVATE,
                           "inputSchema": {"type": "object"}}],
        )
        self.assertEqual((started["model"], started["reasoningEffort"]), (ASTRA, "high"))
        self.assertEqual(started["sandbox"]["type"], "externalSandbox")
        self.assertEqual(started["approvalPolicy"], "on-request")
        key = started["thread"]["id"]
        params = mobile.turn_params(key, "desktop-first", "hi")
        turn = (await self.rpc("turn/start", "TurnStart", **params))["turn"]["id"]
        completed = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        self.assertEqual(completed["params"]["turn"]["status"], "completed")
        usage = next(m["params"] for m in self.buffers["alpha"] if m.get("method") == "thread/tokenUsage/updated")
        self.assertEqual((usage["turnId"], usage["threadId"]), (turn, key))
        self.assertEqual(usage["tokenUsage"]["last"]["totalTokens"], 143982)
        self.assertEqual(usage["tokenUsage"]["modelContextWindow"], 262144)
        methods = [m.get("method") for m in self.buffers["alpha"]]
        self.assertLess(methods.index("thread/settings/updated"), methods.index("turn/started"))
        notice = self.buffers["alpha"][methods.index("thread/settings/updated")]
        effective = notice["params"]["threadSettings"]
        self.assertEqual(effective["collaborationMode"]["settings"]["model"], ASTRA)
        self.assertEqual((effective["model"], effective["effort"]), (ASTRA, "high"))
        worker = self.host.engines[key]
        self.assertIn(ASTRA, worker.argv)
        self.assertIn("high", worker.argv)
        self.assertNotIn(PRIVATE, repr((worker.sent, worker.argv)))
        messages = self.buffers["alpha"]
        self.assertNotIn(PRIVATE, json.dumps(messages))
        by_method = {}
        for m in messages:
            if "method" in m:
                by_method.setdefault(m["method"], []).append(m["params"])
        for method, schema in {
            "thread/started": "ThreadStarted", "turn/started": "TurnStarted",
            "thread/tokenUsage/updated": "ThreadTokenUsageUpdated",
            "thread/settings/updated": "ThreadSettingsUpdated",
            "item/started": "ItemStarted", "item/completed": "ItemCompleted",
            "item/reasoning/summaryPartAdded": "ReasoningSummaryPartAdded",
            "item/reasoning/summaryTextDelta": "ReasoningSummaryTextDelta",
            "item/commandExecution/outputDelta": "CommandExecutionOutputDelta",
            "item/agentMessage/delta": "AgentMessageDelta", "turn/completed": "TurnCompleted",
        }.items():
            self.assertIn(method, by_method)
            for p in by_method[method]:
                self.schema("v2/" + schema + "Notification.json", p)
        items = [p["item"] for p in by_method["item/completed"] if p["item"]["type"] != "userMessage"]
        self.assertEqual([it["type"] for it in items],
                         ["reasoning", "commandExecution", "reasoning", "agentMessage"])
        self.assertEqual(items[-1]["text"], "Hello")
        for item, expected in zip(items[::2], ["first summary", "after tool"]):
            chunks = by_method["item/reasoning/summaryTextDelta"]
            self.assertEqual("".join(c["delta"] for c in chunks if c["itemId"] == item["id"]), expected)
            self.assertEqual(item["summary"], [expected])
        self.assertEqual((await self.rpc("turn/start", **params))["turn"]["id"], turn)
        self.assertEqual(len([x for x in worker.sent if x["type"] == "prompt"]), 1)
        await self.relay.sockets["alpha"].send_json(dict(type="client_closed", client_id=self.client))
        async with asyncio.timeout(10):
            while any(k == "alpha" for k, _ in self.svc.connections):
                await asyncio.sleep(0.05)
        self.client = "second-mac"
        await self.initialize()
        resumed = await self.rpc("thread/resume", "ThreadResume", threadId=key)
        history = await self.rpc("thread/read", "ThreadRead", threadId=key, includeTurns=True)
        for reply in (resumed, history):
            self.assertEqual(len(reply["thread"]["turns"]), 1)
            self.assertIn("Hello", repr(reply))
            self.assertNotIn("first summary", repr(reply))
            self.assertNotIn("after tool", repr(reply))
            self.assertNotIn(PRIVATE, repr(reply))
        await self.validate_schema()

    async def test_pi_visible_summary_replay(self):
        self.host.profile.options["persist_visible_summaries"] = True
        key = (await self.rpc("thread/start", "ThreadStart", model=LOCAL))["thread"]["id"]
        await self.rpc("turn/start", "TurnStart", **mobile.turn_params(key, "retain", "hi"))
        done = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        live = [m["params"]["item"] for m in self.buffers["alpha"]
                if m.get("method") == "item/completed" and m["params"]["item"]["type"] == "reasoning"]
        self.assertEqual([i["summary"] for i in live], [["first summary"], ["after tool"]])
        self.assertNotIn(PRIVATE, repr(self.buffers["alpha"]))
        self.client = "mobile"
        await self.initialize()
        resumed = await self.rpc("thread/resume", "ThreadResume", threadId=key)
        read = await self.rpc("thread/read", "ThreadRead", threadId=key, includeTurns=True)
        page = await self.rpc("thread/items/list", "ThreadItemsList", threadId=key, sortDirection="asc")
        for items in (done["params"]["turn"]["items"], resumed["thread"]["turns"][0]["items"],
                      read["thread"]["turns"][0]["items"], [r["item"] for r in page["data"]]):
            self.assertEqual([i for i in items if i["type"] == "reasoning"], live)
            self.assertNotIn(PRIVATE, repr(items))
        await self.validate_schema()

    async def test_desktop_cancel_during_thinking(self):
        self.host.profile.options["persist_visible_summaries"] = True
        thread = await self.rpc("thread/start", "ThreadStart", model=LOCAL)
        key = thread["thread"]["id"]
        turn = await self.rpc("turn/start", "TurnStart", **mobile.turn_params(key, "cancel", "wait"))
        await self.receive("alpha", lambda m: m.get("method") == "item/reasoning/summaryTextDelta")
        await self.rpc("turn/interrupt", "TurnInterrupt", threadId=key, turnId=turn["turn"]["id"])
        done = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        self.assertEqual(done["params"]["turn"]["status"], "interrupted")
        self.assertNotIn("first summary", repr(done))
        self.assertNotIn(key, self.host.active)
        await self.validate_schema()

    async def test_desktop_temporary_helper_only_falls_back_when_requested(self):
        await self.reject("thread/start", model="not-published", allowProviderModelFallback=True)
        result = await self.rpc("thread/start", ephemeral=True, model="not-published",
                                permissions=":read-only", allowProviderModelFallback=True)
        self.assertEqual(result["model"], LOCAL)
        self.assertTrue(result["thread"]["ephemeral"])
        self.assertEqual((await self.rpc("thread/list"))["data"], [])

    async def test_desktop_invalid_config_no_partial_thread(self):
        for bad in ({"ephemeral": 1}, {"dynamicTools": [PRIVATE]},
                    {"baseInstructions": [PRIVATE]}, {"model": PRIVATE},
                    {"model": ASTRA, "config": {"model_reasoning_effort": PRIVATE}},
                    {"cwd": str(self.home / "beta")}):
            await self.reject("thread/start", **bad)
        self.assertEqual((await self.rpc("thread/list"))["data"], [])
        self.assertFalse(self.host.active)

    async def test_parallel_temporary_request_does_not_disrupt_approval_or_answer(self):
        main = await self.rpc("thread/start", "ThreadStart", model=LOCAL, dynamicTools=[])
        key = main["thread"]["id"]
        params = mobile.turn_params(key, "ask", "ask", "on-request")
        start = await self.rpc("turn/start", "TurnStart", **params)
        request = await self.receive("alpha", lambda m: m.get("method") == "item/commandExecution/requestApproval")
        temporary = await self.rpc("thread/start", "ThreadStart", ephemeral=True, baseInstructions=PRIVATE,
                                   permissions=":read-only", model=LOCAL, dynamicTools=None)
        self.assertTrue(temporary["thread"]["ephemeral"])
        self.assertIn(key, self.host.active)
        self.assertIn(request["id"], self.host.approvals)
        # Another authenticated client cannot answer this client's approval.
        await self.relay.send("alpha", "second-mac", {"id": request["id"], "result": {"decision": "accept"}})
        await self.relay.send("alpha", self.client, {"id": request["id"], "result": {"decision": "decline"}})
        done = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        self.assertEqual(done["params"]["turn"]["id"], start["turn"]["id"])
        self.assertEqual(done["params"]["turn"]["status"], "completed")
        self.assertFalse(self.host.approvals)
        self.assertNotIn(PRIVATE, repr(self.buffers["alpha"]))
        self.assertIn("declined", repr(done))
        self.assertNotIn("unauthorized", repr(done))
        rows = (await self.rpc("thread/list", "ThreadList"))["data"]
        self.assertEqual([x["id"] for x in rows], [key])
        events = self.buffers["alpha"]
        summary_end = next(i for i,m in enumerate(events) if m.get("method") == "item/completed"
                           and m["params"]["item"]["type"] == "reasoning")
        self.assertLess(summary_end, events.index(request))
        await self.validate_schema()

    async def test_ios_resume_mid_answer_and_reload(self):
        paused, release = asyncio.Event(), asyncio.Event()

        class StreamingPi(FixturePi):
            async def records(self):
                async for event in super().records():
                    if event.get("assistantMessageEvent", {}).get("type") == "text_delta":
                        yield dict(type="message_update", assistantMessageEvent=dict(type="text_delta", delta="prefix "))
                        paused.set()
                        await release.wait()
                    yield event

        self.host.factory = StreamingPi
        self.host.profile.options["persist_visible_summaries"] = True
        key = (await self.rpc("thread/start", "ThreadStart", model=LOCAL, historyMode="paginated"))["thread"]["id"]
        before = await self.rpc("thread/resume", "ThreadResume", threadId=key, excludeTurns=True)
        turn = (await self.rpc("turn/start", "TurnStart", **mobile.turn_params(key, "first", "hi")))["turn"]
        try:
            await asyncio.wait_for(paused.wait(), 5)
            await self.receive("alpha", lambda m: m.get("method") == "item/agentMessage/delta")
            self.client = "rejoining"
            await self.initialize()
            during = await self.rpc("thread/resume", "ThreadResume", threadId=key, excludeTurns=True)
            self.assertIsNone(during.get("itemsRevision"))
            page = await self.rpc("thread/items/list", "ThreadItemsList", threadId=key, turnId=turn["id"],
                                  cursor=during["itemsBackwardsCursor"], sortDirection="desc")
            prefix = page["data"][0]["item"]
            self.assertEqual(prefix["text"], "prefix ")
            starts = [m["params"]["item"] for m in self.buffers["alpha"] if m.get("method") == "item/started"
                      and m["params"]["item"]["id"] == prefix["id"]]
            self.assertEqual([item["text"] for item in starts], ["", "prefix "])
            for m in self.buffers["alpha"]:
                if m.get("method") == "item/started" and m["params"]["item"]["id"] == prefix["id"]:
                    self.schema("v2/ItemStartedNotification.json", m["params"])
        finally:
            release.set()
        done = await self.receive("alpha", lambda m: m.get("method") == "turn/completed")
        self.schema("v2/TurnCompletedNotification.json", done["params"])
        final = done["params"]["turn"]
        self.assertEqual(final["itemsView"], "summary")
        self.assertEqual(len(final["items"]), 1)
        self.assertEqual(final["items"][0]["text"], "prefix Hello")
        self.assertEqual(final["items"][0]["id"], prefix["id"])
        reopened = await self.rpc("thread/resume", "ThreadResume", threadId=key, excludeTurns=True)
        heads = await self.rpc("thread/turns/list", "ThreadTurnsList", threadId=key, itemsView="notLoaded")
        self.assertTrue(reopened["itemsRevision"])
        self.assertNotEqual(before.get("itemsRevision"), reopened["itemsRevision"])
        self.assertEqual(reopened["itemsRevision"], heads["itemsRevision"])
        history = await self.rpc("thread/read", "ThreadRead", threadId=key, includeTurns=True)
        items = history["thread"]["turns"][0]["items"]
        self.assertEqual([i["type"] for i in items],
                         ["userMessage", "reasoning", "commandExecution", "reasoning", "agentMessage"])
        self.assertEqual(items[-1], final["items"][0])
        await self.validate_schema()

    async def test_ios_reconnect_paginated_history(self):
        started = await self.rpc("thread/start", "ThreadStart", model=LOCAL, historyMode="paginated")
        key = started["thread"]["id"]
        ids = []
        for tag in ("one", "two"):
            result = await self.rpc("turn/start", "TurnStart", **mobile.turn_params(key, tag, "hi"))
            ids.append(result["turn"]["id"])
            await self.receive("alpha", lambda m: m.get("method") == "turn/completed"
                               and m["params"]["turn"]["id"] == ids[-1])
        # A long earlier turn must not leak into the newest turn's page.
        older = self.host.store.turns(key)[0]
        older["items"][1:-1] = [dict(id=f"summary-{n}", type="reasoning", summary=["sample"], content=[])
                                for n in range(394)]
        self.host.store.save_turn(older)
        self.client = "reopened"
        await self.initialize()
        resumed = await self.rpc("thread/resume", "ThreadResume", threadId=key, excludeTurns=True)
        self.assertEqual(resumed["thread"]["turns"], [])
        cursor = resumed["turnsBackwardsCursor"]
        self.assertTrue(cursor)
        for expected in reversed(ids):
            page = await self.rpc("thread/turns/list", "ThreadTurnsList", threadId=key,
                                  sortDirection="desc", cursor=cursor, limit=1, itemsView="full")
            self.assertEqual([t["id"] for t in page["data"]], [expected])
            self.assertEqual(page["data"][0]["items"][-1]["text"], "Hello")
            cursor = page["nextCursor"]
        self.assertIsNone(cursor)
        partial = await self.rpc("thread/resume", "ThreadResume", threadId=key, excludeTurns=True,
                                 initialTurnsPage={"limit":1,"itemsView":"summary"})
        self.assertEqual(partial["initialTurnsPage"]["data"][0]["id"], ids[-1])
        self.assertEqual(partial["itemsBackwardsCursor"], resumed["itemsBackwardsCursor"])
        cursor = resumed["itemsBackwardsCursor"]
        self.assertTrue(cursor)
        got = []
        for _ in range(10):
            page = await self.rpc("thread/items/list", "ThreadItemsList", threadId=key,
                                  sortDirection="desc", cursor=cursor, limit=100)
            got.extend(r["item"]["id"] for r in page["data"])
            cursor = page["nextCursor"]
            if not cursor:
                break
        turns = self.host.store.turns(key)
        # The mobile client reuses one thread-level head when expanding each turn.
        for t in turns:
            cursor = resumed["itemsBackwardsCursor"]
            selected = []
            for _ in range(5):
                page = await self.rpc("thread/items/list", "ThreadItemsList", threadId=key,
                                      turnId=t["id"], sortDirection="desc", cursor=cursor, limit=100)
                self.assertTrue(all(r["turnId"] == t["id"] for r in page["data"]))
                selected.extend(r["item"]["id"] for r in page["data"])
                cursor = page["nextCursor"]
                if not cursor:
                    break
            self.assertEqual(selected, [i["id"] for i in reversed(t["items"])])
        await self.reject("thread/items/list", threadId=key, turnId=ids[0],
                          cursor={"type":"item","itemId":turns[-1]["items"][0]["id"]})
        self.assertEqual(got, [i["id"] for t in turns for i in t["items"]][::-1])
        await self.validate_schema()
