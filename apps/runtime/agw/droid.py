"""Factory Droid Exec stream-jsonrpc adapter.

Protocol reference: https://docs.factory.com/droid-exec/stream-jsonrpc-reference
Permission requests are answered once, solely from the gateway's approval.
"""

import asyncio
import contextlib
import json
from pathlib import Path
import uuid

from .backend import LoginRequired
from .cli_backends import InputProcess
from .models import LEVELS, Model, default_level
from .model_lists import display_name, safe_slug


class Droid(InputProcess):
    capabilities = frozenset({"resume", "approve"})

    def __init__(self, ctx):
        super().__init__(ctx)
        self.pending = {}
        self.questions = set()
        self.reader = None
        self.events = None
        self.approve = None

    @staticmethod
    def envelope(kind, **fields):
        return dict(
            jsonrpc="2.0",
            type=kind,
            factoryApiVersion="1.0.0",
            factoryProtocolVersion="1.406.0",
            **fields,
        )

    def arguments(self):
        return [
            self.ctx.command,
            "exec",
            "--input-format",
            "stream-jsonrpc",
            "--output-format",
            "stream-jsonrpc",
        ]

    @staticmethod
    def parse_catalog(result):
        rows = result.get("models") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            return ()
        found = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("disabled", False) is not False:
                continue
            ident = row.get("id")
            if not safe_slug(ident) or ident in found:
                continue
            name = display_name(row.get("displayName"), ident)
            supported = row.get("supportedReasoningEfforts", [])
            disabled = row.get("disabledReasoningEfforts", [])
            if not isinstance(supported, list) or not isinstance(disabled, list):
                continue
            efforts = tuple(
                level
                for level in LEVELS
                if level in supported and level not in disabled
            )
            default = default_level(efforts, row.get("defaultReasoningEffort"))
            found[ident] = Model(ident, name, ident, efforts, default)
        return tuple(found.values())

    async def catalog(self):
        # Discovery has its own short-lived process and never creates a session.
        if self.proc:
            return ()
        self.events = asyncio.Queue(maxsize=1024)
        try:
            async with asyncio.timeout(15):
                await self.start(self.arguments())
                self.reader = asyncio.create_task(self.read())
                result = await self.call(
                    "droid.list_models", {"includeDisabled": False}
                )
                return self.parse_catalog(result)
        except (RuntimeError, OSError, TimeoutError, ValueError):
            return ()
        finally:
            await self.cancel()

    async def call(self, method, params):
        ident = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[ident] = future
        try:
            await self.send(
                self.envelope("request", id=ident, method=method, params=params)
            )
            return await asyncio.wait_for(future, 30)
        finally:
            self.pending.pop(ident, None)

    async def answer(self, message):
        ident = message["id"]
        method = message.get("method")
        params = message.get("params") or {}
        try:
            if method == "droid.request_permission" and params.get(
                "confirmationType"
            ) not in ("edit", "exec", "create", "apply_patch", "mcp_tool", "script"):
                result = {"selectedOption": "cancel"}
            elif method == "droid.request_permission":
                # A single decision applies to all listed tool uses. Show the
                # complete requested details, and refuse oversized requests.
                details = params.get("details") or {}
                command = json.dumps(
                    {
                        "confirmation": params.get("confirmationType"),
                        "details": details,
                        "toolUses": params.get("toolUses"),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                allowed = bool(
                    command and len(command) <= 16384
                ) and await self.approve(
                    {"command": command, "reason": "Droid requested permission once"}
                )
                result = {
                    "selectedOption": "proceed_once" if allowed is True else "cancel"
                }
            elif method == "droid.ask_user":
                # The gateway approval channel cannot collect free-text answers.
                result = {"cancelled": True, "answers": []}
            else:
                await self.send(
                    self.envelope(
                        "response",
                        id=ident,
                        error={"code": -32601, "message": "Unsupported request"},
                    )
                )
                return
            await self.send(self.envelope("response", id=ident, result=result))
        except (OSError, RuntimeError, ValueError):
            with contextlib.suppress(OSError, RuntimeError):
                await self.send(
                    self.envelope(
                        "response",
                        id=ident,
                        error={"code": -32603, "message": "Request unavailable"},
                    )
                )

    async def read(self):
        try:
            async for message in self.records():
                kind, ident = message.get("type"), message.get("id")
                if kind == "response" and isinstance(ident, str):
                    future = self.pending.get(ident)
                    if future and not future.done():
                        error = message.get("error")
                        if isinstance(error, dict):
                            exc = (
                                LoginRequired()
                                if error.get("code") == -32001
                                else RuntimeError("Droid request failed")
                            )
                            future.set_exception(exc)
                        else:
                            future.set_result(message.get("result") or {})
                elif kind == "request" and isinstance(ident, str):
                    if len(self.questions) >= 16:
                        raise RuntimeError("Too many Droid requests")
                    task = asyncio.create_task(self.answer(message))
                    self.questions.add(task)
                    task.add_done_callback(self.questions.discard)
                elif kind == "notification":
                    if self.events.full():
                        raise RuntimeError("Droid event limit")
                    self.events.put_nowait(message)
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError("Droid disconnected"))
            # Wake the consumer even if the stream ended under backpressure.
            if self.events is not None:
                if self.events.full():
                    self.events.get_nowait()
                self.events.put_nowait(None)

    async def cancel(self):
        tasks = list(self.questions)
        if self.reader:
            tasks.append(self.reader)
        self.reader = None
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.questions.clear()
        for future in self.pending.values():
            if not future.done():
                future.cancel()
        self.pending.clear()
        await super().cancel()

    async def run(self, prompt, emit, approve):
        self.approve = approve
        self.events = asyncio.Queue(maxsize=1024)
        await self.begin_input()
        self.reader = asyncio.create_task(self.read())
        try:
            if self.ctx.session_id:
                sid = self.ctx.session_id
                loaded = await self.call(
                    "droid.load_session",
                    {
                        "sessionId": sid,
                        "disableBuiltinSkills": True,
                    },
                )
                cwd = loaded.get("cwd") or (loaded.get("session") or {}).get("cwd")
                if (
                    not isinstance(cwd, str)
                    or Path(cwd).resolve() != self.ctx.cwd.resolve()
                ):
                    raise RuntimeError("Droid session directory mismatch")
                # Never inherit broader autonomy from an existing session.
                settings = {"autonomyLevel": "off"}
                if self.ctx.model:
                    settings["modelId"] = self.ctx.model
                if self.ctx.options.get("_effort") in LEVELS:
                    settings["reasoningEffort"] = self.ctx.options["_effort"]
                await self.call("droid.update_session_settings", settings)
            else:
                params = {
                    "machineId": str(
                        uuid.uuid5(uuid.NAMESPACE_OID, str(self.ctx.state))
                    ),
                    "cwd": str(self.ctx.cwd),
                    "autonomyLevel": "off",
                    "disableBuiltinSkills": True,
                }
                if self.ctx.model:
                    params["modelId"] = self.ctx.model
                if self.ctx.options.get("_effort") in LEVELS:
                    params["reasoningEffort"] = self.ctx.options["_effort"]
                created = await self.call("droid.initialize_session", params)
                sid = created.get("sessionId")
                if not isinstance(sid, str) or not sid or len(sid) > 4096:
                    raise RuntimeError("Invalid Droid session")
            self.ctx.session_id = sid
            await emit({"type": "session", "id": sid})
            await self.call(
                "droid.add_user_message",
                {
                    "text": prompt,
                    "messageId": uuid.uuid4().hex,
                },
            )
            saw_error = False
            while True:
                try:
                    event = (
                        await asyncio.wait_for(self.events.get(), 2)
                        if saw_error
                        else await self.events.get()
                    )
                except TimeoutError:
                    raise RuntimeError("Droid reported an error") from None
                if event is None:
                    raise RuntimeError("Droid exited before completing the turn")
                if event.get("method") != "droid.session_notification":
                    continue
                params = event.get("params") or {}
                if params.get("sessionId") not in (None, sid):
                    continue
                n = params.get("notification") or {}
                kind = n.get("type")
                if kind == "assistant_text_delta" and isinstance(
                    n.get("textDelta"), str
                ):
                    await emit({"type": "text", "delta": n["textDelta"]})
                elif kind == "tool_call":
                    tool = n.get("toolUse") or {}
                    await emit(
                        {
                            "type": "tool_start",
                            "id": str(tool.get("id") or ""),
                            "name": str(tool.get("name") or "tool"),
                            "command": json.dumps(
                                tool.get("input") or {}, ensure_ascii=False
                            ),
                        }
                    )
                elif kind == "tool_result":
                    content = n.get("content") or ""
                    if not isinstance(content, str):
                        content = json.dumps(content, ensure_ascii=False)
                    await emit(
                        {
                            "type": "tool_end",
                            "id": str(n.get("toolUseId") or ""),
                            "ok": not n.get("isError", False),
                            "output": content,
                        }
                    )
                elif kind == "error":
                    # The subsequent completion reports model authentication
                    # failure without exposing native diagnostic text.
                    saw_error = True
                elif kind == "agent_turn_completed":
                    reason = n.get("reason")
                    if reason == "model_authentication_failed":
                        raise LoginRequired()
                    if reason != "completed" or saw_error:
                        raise RuntimeError("Droid turn did not complete")
                    return
        finally:
            await self.cancel()
