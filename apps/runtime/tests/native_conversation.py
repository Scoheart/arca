"""Shared mobile exchange for real native workers with local synthetic models."""

import asyncio
import json

try:
    from . import mobile_scenario as mobile
except ImportError:
    import mobile_scenario as mobile


def loopback_only(ctx):
    prefix = list(ctx.prefix)
    prefix[-1] += (
        '\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:*"))'
    )
    ctx.prefix = tuple(prefix)


class NativeClient:
    """In-process client with the same reply, approval and turn checks for each CLI."""

    def __init__(self, test, host):
        self.test = test
        self.host = host
        self.messages = []
        self.approvals = []
        self.completed = asyncio.Event()
        self.sequence = 0

    async def __call__(self, message):
        self.messages.append(json.loads(json.dumps(message)))
        if message.get("method") == "turn/completed":
            self.completed.set()
        if message.get("method") == "item/commandExecution/requestApproval":
            self.approvals.append(message["id"])
            await self.host.handle(
                self, {"id": message["id"], "result": {"decision": "decline"}}
            )

    async def rpc(self, method, **params):
        self.sequence += 1
        ident = self.sequence
        await self.host.handle(self, {"id": ident, "method": method, "params": params})
        reply = next(m for m in self.messages if m.get("id") == ident)
        self.test.assertNotIn("error", reply, f"{method}: {reply.get('error')}")
        return reply["result"]

    def text(self):
        return "".join(
            m["params"]["delta"]
            for m in self.messages
            if m.get("method") == "item/agentMessage/delta"
        )

    async def send(self, key, ident, prompt, policy="never", timeout=60):
        self.completed.clear()
        start = len(self.messages)
        turn = await self.rpc(
            "turn/start", **mobile.turn_params(key, ident, prompt, policy)
        )
        await asyncio.wait_for(self.completed.wait(), timeout)
        mobile.assert_reply(self.test, self.messages[start:], key, turn["turn"]["id"])
        return turn["turn"]["id"]


async def conversation(test, host, home):
    client = NativeClient(test, host)
    model = await mobile.select_model(client.rpc)
    cwd = await mobile.prepare_directory(client.rpc, home)
    started = await client.rpc("thread/start", cwd=str(cwd), model=model)
    key = started["thread"]["id"]
    for ident, prompt, policy in (
        ("first", "test", "never"),
        ("second", "again", "on-failure"),
    ):
        if ident == "second":
            await host.release(key)
            resumed = await client.rpc("thread/resume", threadId=key)
            test.assertEqual(resumed["thread"]["turns"][0]["status"], "completed")
            test.assertEqual(resumed["approvalPolicy"], "on-request")
            test.assertEqual(resumed["sandbox"]["type"], "externalSandbox")
        await client.send(key, ident, prompt, policy)
    return client.approvals
