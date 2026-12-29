"""Native Messages JSONL. Qwen and Grok share output, but not input or approval."""

import asyncio
import json
import uuid

from .backend import LoginRequired
from .cli_backends import InputProcess
from .models import TRANSPORT_LEVELS


def _text(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    return "".join(
        b["text"]
        for b in value
        if isinstance(b, dict)
        and b.get("type") == "text"
        and isinstance(b.get("text"), str)
    )


def _failure(record):
    # Diagnostics can contain OAuth URLs or credentials. Never forward them.
    detail = str(record).lower()
    if any(
        token in detail
        for token in (
            "authentication",
            "not logged in",
            "login required",
            "auth type",
            "please log in",
            "unauthorized",
            "api key",
            "api_key",
            "sign in",
        )
    ):
        raise LoginRequired()
    raise RuntimeError("Agent reported an error")


class MessagesBackend(InputProcess):
    capabilities = frozenset({"resume"})
    output_format = "stream-json"

    def arguments(self):
        args = [
            self.ctx.command,
            "--output-format",
            self.output_format,
            "--include-partial-messages",
        ]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        if self.ctx.session_id:
            # Both clients use UUIDs for their local conversation files.
            args += ["--resume", str(uuid.UUID(self.ctx.session_id))]
        return args

    async def control(self, record, approve):
        raise RuntimeError("Unexpected control request")

    async def run(self, prompt, emit, approve):
        await self.begin_input()
        try:
            records = self.records()
            await self.submit(prompt, records)
            await self.project(records, emit, approve)
        finally:
            await self.cancel()

    async def project(self, records, emit, approve):
        session = None
        partial = ""
        answered = False
        tools = set()
        async for record in records:
            kind = record.get("type")
            if kind == "control_request":
                await self.control(record, approve)
                continue
            if kind == "error":
                _failure(record)
            if record.get("parent_tool_use_id"):
                continue
            if kind == "result" and (
                record.get("is_error") or record.get("subtype") != "success"
            ):
                _failure(record)
            sid = record.get("session_id")
            if sid:
                if not isinstance(sid, str) or str(uuid.UUID(sid)) != sid:
                    raise RuntimeError("Invalid conversation ID")
                if (self.ctx.session_id and self.ctx.session_id != sid) or (
                    session and session != sid
                ):
                    raise RuntimeError("Unexpected conversation")
                if not session:
                    session = sid
                    self.ctx.session_id = sid
                    await emit({"type": "session", "id": sid})
            if kind == "stream_event":
                event = record.get("event") or {}
                if event.get("type") == "message_start":
                    partial = ""
                elif event.get("type") == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and isinstance(
                        delta.get("text"), str
                    ):
                        text = delta["text"]
                        if text:
                            partial += text
                            answered = True
                            await emit({"type": "text", "delta": text})
                    else:
                        # Acknowledge activity without storing reasoning or fragments of tool input.
                        await emit({"type": "progress"})
            elif kind in {"assistant", "user"}:
                blocks = (record.get("message") or {}).get("content", [])
                if kind == "assistant":
                    full = _text(blocks)
                    if full.startswith(partial) and len(full) > len(partial):
                        await emit({"type": "text", "delta": full[len(partial) :]})
                        answered = True
                    partial = ""
                for block in blocks if isinstance(blocks, list) else ():
                    if not isinstance(block, dict):
                        continue
                    if kind == "assistant" and block.get("type") == "tool_use":
                        ident = block.get("id")
                        if not ident or ident in tools:
                            continue
                        tools.add(ident)
                        await emit(
                            {
                                "type": "tool_start",
                                "id": ident,
                                "name": block.get("name"),
                                "command": json.dumps(
                                    block.get("input", {}), ensure_ascii=False
                                ),
                            }
                        )
                    elif kind == "user" and block.get("type") == "tool_result":
                        ident = block.get("tool_use_id")
                        if ident in tools:
                            tools.remove(ident)
                            await emit(
                                {
                                    "type": "tool_end",
                                    "id": ident,
                                    "ok": not block.get("is_error"),
                                    "output": _text(block.get("content")),
                                }
                            )
            elif kind == "result":
                if not session:
                    raise RuntimeError("Missing conversation ID")
                if not answered and (answer := _text(record.get("result"))):
                    await emit({"type": "text", "delta": answer})
                return
        raise RuntimeError("Agent exited without a result")


class Qwen(MessagesBackend):
    capabilities = frozenset({"resume", "approve"})

    def arguments(self):
        args = super().arguments() + [
            "--input-format",
            "stream-json",
            "--approval-mode",
            "default",
        ]
        if self.ctx.env.get("OPENAI_API_KEY"):
            args += ["--auth-type", "openai"]
        return args

    async def submit(self, prompt, records):
        # First frame selects Qwen's SDK mode. Direct prompt mode has no permission channel.
        ident = str(uuid.uuid4())
        await self.send(
            {
                "type": "control_request",
                "request_id": ident,
                "request": {"subtype": "initialize"},
            }
        )
        async with asyncio.timeout(30):
            async for record in records:
                if record.get("type") in {"error", "result"}:
                    _failure(record)
                if record.get("type") == "control_response":
                    reply = record.get("response") or {}
                    if (
                        reply.get("request_id") != ident
                        or reply.get("subtype") != "success"
                    ):
                        _failure(reply)
                    break
            else:
                raise RuntimeError("Qwen initialization failed")
        await self.send(
            {
                "type": "user",
                "message": {"role": "user", "content": prompt},
                "parent_tool_use_id": None,
            }
        )

    async def control(self, record, approve):
        request = record.get("request") or {}
        ident = record.get("request_id")
        if not isinstance(ident, str) or not ident:
            raise RuntimeError("Invalid control request")
        permitted = False
        if request.get("subtype") == "can_use_tool" and request.get("tool_name"):
            command = json.dumps(
                {"tool": request["tool_name"], "input": request.get("input")},
                ensure_ascii=False,
            )
            if len(command) <= 16384:
                try:
                    async with asyncio.timeout(50):
                        permitted = await approve(
                            {"command": command, "reason": "Qwen Code tool request"}
                        )
                except TimeoutError:
                    pass
        answer = (
            {"behavior": "allow"}
            if permitted is True
            else {"behavior": "deny", "message": "Not approved"}
        )
        await self.send(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": ident,
                    "response": answer,
                },
            }
        )


class Grok(MessagesBackend):
    """Native headless mode, no ACP or automatic permission grants."""

    output_format = "streaming-messages-json"

    def arguments(self):
        args = super().arguments()
        level = self.ctx.options.get("_effort")
        if level in TRANSPORT_LEVELS["grok"]:
            args += ["--reasoning-effort", level]
        if not self.ctx.session_id:
            args += ["--session-id", str(uuid.uuid4())]
        return args + [
            "--no-auto-update",
            "--no-leader",
            "--no-memory",
            "--no-subagents",
            "--disable-web-search",
            "--permission-mode",
            "dontAsk",
            "--tools",
            "read_file,grep,list_dir",
            "--deny",
            "MCPTool(*)",
            "--prompt-file",
            "/dev/stdin",
        ]

    async def submit(self, prompt, records):
        # Even an arbitrary multi-line prompt stays out of the process list.
        self.proc.stdin.write(prompt.encode())
        await self.proc.stdin.drain()
        self.proc.stdin.close()
