"""Native JSONL subprocess backends. No shell and no inherited environment."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import signal
import stat
from pathlib import Path

from .backend import Backend, Context, LoginRequired
from .catalog import create as create
from .models import TRANSPORT_LEVELS
from .strata_effort import request_options as strata_options
from .pi_output import Previews, display_args
from .tool_cards import exit_code

SDK = Path(__file__).resolve().parent.parent / "sdk" / "bridge.mjs"


def line(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode()


class ProcessBackend(Backend):
    capabilities = frozenset({"resume"})

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.proc = None
        self.write_lock = asyncio.Lock()

    async def send(self, obj: dict) -> None:
        async with self.write_lock:
            if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
                raise RuntimeError("Native process is unavailable")
            self.proc.stdin.write(line(obj))
            await self.proc.stdin.drain()

    async def start(self, args: list[str], *, stdin=True, capture_stderr=False) -> None:
        if self.proc:
            raise RuntimeError("A turn is already running")
        try:
            self.proc = await self.ctx.launch(args, stdin=stdin, stderr=capture_stderr)
        except OSError as exc:
            raise RuntimeError("Could not start native backend") from exc

    async def records(self):
        assert self.proc and self.proc.stdout
        while raw := await self.proc.stdout.readline():
            try:
                obj = json.loads(raw)
            except (ValueError, UnicodeError):
                continue
            if isinstance(obj, dict):
                yield obj

    async def cancel(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        if p.stdin:
            p.stdin.close()
        # The leader may have exited while its native CLI descendants remain.
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        if p.returncode is None:
            try:
                await asyncio.wait_for(p.wait(), 2)
            except asyncio.TimeoutError:
                pass
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()


class InputProcess(ProcessBackend):
    """A one-turn CLI that does no work until it receives input on stdin."""

    prepared = False

    def arguments(self):
        raise NotImplementedError

    async def prepare(self, emit):
        await self.start(self.arguments())
        self.prepared = True

    async def begin_input(self):
        if not self.prepared:
            await self.start(self.arguments())
        self.prepared = False

    async def cancel(self):
        self.prepared = False
        await super().cancel()


class Pi(InputProcess):
    capabilities = frozenset({"resume", "steer", "queue"})

    def _native_images(self, refs=None):
        """Read only trusted, per-turn worker files into Pi's native image shape."""
        refs = refs if refs is not None else self.ctx.options.get("_agw_attachment_files", [])
        if not isinstance(refs, list) or len(refs) > 8:
            raise ValueError("Invalid private image input")
        root = Path(self.ctx.state).resolve(strict=True)
        images = []
        total = 0
        for ref in refs:
            if not isinstance(ref, dict) or not isinstance(ref.get("path"), str):
                raise ValueError("Invalid private image input")
            ident, mime = ref.get("attachmentId"), ref.get("mimeType")
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(mime)
            if not ext or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
                raise ValueError("Invalid private image input")
            path = Path(ref["path"])
            try:
                resolved = path.resolve(strict=True)
            except OSError:
                raise ValueError("Private image is unavailable") from None
            if resolved.parent != root / "attachments" or resolved.name != ident + ext or path.is_symlink():
                raise ValueError("Private image is outside the worker state")
            fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 5 * 1024 * 1024:
                    raise ValueError("Private image is unavailable")
                data = bytearray()
                while len(data) <= st.st_size:
                    block = os.read(fd, min(128 * 1024, st.st_size - len(data)))
                    if not block:
                        break
                    data.extend(block)
                if len(data) != st.st_size:
                    raise ValueError("Private image changed while reading")
            finally:
                os.close(fd)
            total += len(data)
            if total > 5 * 1024 * 1024:
                raise ValueError("Private image input is too large")
            images.append({"type": "image", "mimeType": mime, "data": base64.b64encode(data).decode("ascii")})
        return images

    async def steer(self, prompt: str, refs=None) -> None:
        message = {"type": "steer", "message": prompt}
        images = self._native_images(refs)
        if images:
            message["images"] = images
        await self.send(message)

    def arguments(self):
        args = [self.ctx.command, "--mode", "rpc"]
        if self.ctx.options.get("_temporary"):
            args += ["--no-session"]
        else:
            args += ["--session-dir", str(self.ctx.state)]
        if self.ctx.session_id and not self.ctx.options.get("_temporary"):
            args += ["--session", self.ctx.session_id]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        level = self.ctx.options.get("_effort")
        args += ["--extension", str(Path(__file__).with_name("pi_gmail.mjs"))]
        options = strata_options(self.ctx)
        if options is not None:
            self.ctx.env["AGW_STRATA_OPTIONS"] = json.dumps(options)
            args += ["--extension", str(Path(__file__).with_name("pi_strata.mjs"))]
        if level in TRANSPORT_LEVELS["pi"]:
            args += ["--thinking", "off" if level == "none" else level]
        return args

    async def run(self, prompt, emit, approve):
        await self.begin_input()
        try:
            previews = Previews()
            reported_clip = False
            window = None
            await self.send({"type": "get_state", "id": "state"})
            request = {"type": "prompt", "id": "prompt", "message": prompt}
            images = self._native_images()
            if images:
                request["images"] = images
            await self.send(request)
            async for e in self.records():
                t = e.get("type")
                if t == "response":
                    if not e.get("success"):
                        raise RuntimeError("Pi rejected the command")
                    if e.get("id") in {"state", "final-state"}:
                        state = e.get("data") or {}
                        model = state.get("model")
                        if isinstance(model, dict):
                            window = model.get("contextWindow")
                        if state.get("sessionFile") and not self.ctx.options.get("_temporary"):
                            await emit({"type": "session", "id": state["sessionFile"]})
                        if e.get("id") == "final-state":
                            return
                    if (
                        e.get("id") == "prompt"
                        and (e.get("data") or {}).get("disposition") == "handled"
                    ):
                        return
                elif t == "message_end":
                    message = e.get("message")
                    if isinstance(message, dict) and message.get("role") == "assistant" and message.get("usage"):
                        await emit({"type": "usage", "usage": message["usage"], "window": window})
                elif t == "message_update":
                    d = e.get("assistantMessageEvent") or {}
                    if d.get("type") == "text_delta":
                        await emit({"type": "text", "delta": d.get("delta", "")})
                    elif self.ctx.options.get("live_reasoning") is not True:
                        continue
                    elif d.get("type") in ("thinking_delta", "thinking_end"):
                        partial = d.get("partial")
                        blocks = partial.get("content") if isinstance(partial, dict) else None
                        index = d.get("contentIndex")
                        block = (blocks[index] if isinstance(blocks, list) and type(index) is int
                                 and 0 <= index < len(blocks) else None)
                        if d.get("redacted") or (isinstance(block, dict) and block.get("redacted")):
                            await emit({"type": "summary_end", "redacted": True})
                        elif d["type"] == "thinking_end":
                            await emit({"type": "summary_end"})
                        elif isinstance(d.get("delta"), str):
                            await emit({"type": "summary_delta", "delta": d["delta"]})
                elif t == "tool_execution_start":
                    await emit(
                        {
                            "type": "tool_start",
                            "id": e.get("toolCallId", ""),
                            "name": e.get("toolName", ""),
                            "command": display_args(e),
                        }
                    )
                elif t == "tool_execution_update":
                    await emit(
                        {
                            "type": "tool_delta",
                            "id": e.get("toolCallId", ""),
                            "delta": previews.render(e.get("partialResult"), partial_id=e.get("toolCallId", "")),
                        }
                    )
                elif t == "tool_execution_end":
                    result = e.get("result")
                    await emit(
                        {
                            "type": "tool_end",
                            "id": e.get("toolCallId", ""),
                            "ok": not (e.get("isError") or
                                       (isinstance(result, dict) and result.get("isError") is True)),
                            "exitCode": exit_code(e, result, result.get("details") if isinstance(result, dict) else None),
                            "output": previews.render(result),
                            "durationMs": e.get("durationMs"),
                        }
                    )
                    previews.partial.pop(e.get("toolCallId"), None)
                    if previews.clipped and not reported_clip:
                        reported_clip = True
                        await emit({"type": "timing", "stage": "tool/previewTruncated"})
                elif t == "extension_ui_request":
                    # Never silently approve extension prompts.
                    if e.get("method") in {"confirm", "select", "input", "editor"}:
                        allowed = await approve(
                            {
                                "command": e.get("title", "Extension request"),
                                "reason": e.get("message", ""),
                            }
                        )
                        reply = {"type": "extension_ui_response", "id": e["id"]}
                        if e["method"] == "confirm":
                            reply["confirmed"] = allowed
                        else:
                            reply["cancelled"] = True
                        await self.send(reply)
                elif t == "agent_end":
                    if any(
                        (m.get("stopReason") == "error")
                        for m in e.get("messages", [])
                        if isinstance(m, dict)
                    ):
                        raise RuntimeError("Pi reported an agent error")
                elif t == "agent_settled":
                    await self.send({"type": "get_state", "id": "final-state"})
            raise RuntimeError("Pi exited before completing the turn")
        finally:
            await self.cancel()


class Gemini(ProcessBackend):
    async def run(self, prompt, emit, approve):
        args = [self.ctx.command, "-p", prompt, "--output-format", "stream-json"]
        if self.ctx.session_id:
            args += ["--resume", self.ctx.session_id]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        await self.start(args, stdin=False)
        finished = False
        try:
            async for e in self.records():
                t = e.get("type")
                if t == "init" and e.get("session_id"):
                    await emit({"type": "session", "id": e["session_id"]})
                elif t == "message" and e.get("role") == "assistant":
                    await emit({"type": "text", "delta": e.get("content", "")})
                elif t == "tool_use":
                    await emit(
                        {
                            "type": "tool_start",
                            "id": e.get("tool_id", ""),
                            "name": e.get("tool_name", ""),
                            "command": json.dumps(
                                e.get("parameters", {}), ensure_ascii=False
                            ),
                        }
                    )
                elif t == "tool_result":
                    await emit(
                        {
                            "type": "tool_end",
                            "id": e.get("tool_id", ""),
                            "ok": e.get("status") == "success",
                            "exitCode": exit_code(e),
                            "output": str(e.get("output", "")),
                        }
                    )
                elif t == "result":
                    finished = True
                    if e.get("status") != "success":
                        raise RuntimeError("Gemini reported an error")
            if not finished or await self.proc.wait() != 0:
                raise RuntimeError("Gemini exited before completing the turn")
        finally:
            await self.cancel()


class Antigravity(ProcessBackend):
    """One bidirectional agy process per thread, one result per prompt."""

    def __init__(self, ctx):
        super().__init__(ctx)
        self.busy = False
        self.diagnostics = None
        self.denied = asyncio.Event()

    async def _diagnostics(self, stream):
        # Headless permission denials can be stderr-only, even on SUCCESS.
        # Never forward stderr (may include OAuth URLs and other private data).
        tail = b""
        turn = self.denied
        while chunk := await stream.read(4096):
            if turn is not self.denied:
                turn, tail = self.denied, b""
            data = tail + chunk.lower()
            if any(
                marker in data
                for marker in (
                    b"permission denied",
                    b"permission was denied",
                    b"soft-denied",
                    b"permissions.allow",
                    b"denied in headless mode",
                )
            ):
                turn.set()
                tail = b""
            else:
                tail = data[-32:]

    async def cancel(self):
        task, self.diagnostics = self.diagnostics, None
        try:
            await super().cancel()
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def close(self):
        # EOF lets an idle CLI flush its native conversation before exiting.
        p = self.proc
        if p and p.stdin and not self.busy:
            p.stdin.close()
            try:
                await asyncio.wait_for(p.wait(), 2)
            except TimeoutError:
                pass
        await self.cancel()

    async def prepare(self, emit):
        if self.proc and self.proc.returncode is not None:
            await self.cancel()
        if self.proc:
            return
        args = [
            self.ctx.command,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
        ]
        if self.ctx.session_id:
            args += ["--conversation", self.ctx.session_id]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        level = self.ctx.options.get("_effort")
        if level in TRANSPORT_LEVELS["antigravity"]:
            args += ["--effort", level]
        await self.start(args, capture_stderr=True)
        self.diagnostics = asyncio.create_task(self._diagnostics(self.proc.stderr))

    async def run(self, prompt, emit, approve):
        if self.busy:
            raise RuntimeError("Antigravity is already running a turn")
        self.busy = True
        try:
            await self.prepare(emit)
            self.denied = asyncio.Event()
            await self.send({"event": "user", "message": {"content": prompt}})
            if self.ctx.on_stage:
                with contextlib.suppress(Exception):
                    self.ctx.on_stage("worker/submitted")
            await self._turn(self.proc.stdout, emit)
        except BaseException:
            # Never retry a submitted prompt, or consume a late result next turn.
            await self.cancel()
            raise
        finally:
            self.busy = False

    async def _turn(self, stream, emit):
        streamed = False
        tools = {}
        finished = set()
        failed_tool = False
        while True:
            async with asyncio.timeout(300):
                raw = await stream.readline()
            if not raw:
                raise RuntimeError("Antigravity exited before result")
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError):
                raise RuntimeError("Invalid Antigravity stream") from None
            if not isinstance(record, dict):
                raise RuntimeError("Invalid Antigravity event")
            kind = record.get("event")
            if kind not in ("init", "step_update", "result"):
                continue
            data = record if kind == "init" else record.get(kind)
            if not isinstance(data, dict):
                raise RuntimeError("Invalid Antigravity payload")
            if kind == "result" and data.get("status") != "SUCCESS":
                if "authentication" in str(data.get("error", "")).lower():
                    raise LoginRequired()
                raise RuntimeError("Antigravity reported an error")
            sid = data.get("conversation_id")
            if sid:
                if (
                    not isinstance(sid, str)
                    or sid.startswith("-")
                    or len(sid) > 4096
                    or (self.ctx.session_id and sid != self.ctx.session_id)
                ):
                    raise RuntimeError("Unexpected Antigravity conversation")
                if not self.ctx.session_id:
                    await emit({"type": "session", "id": sid})
                    self.ctx.session_id = sid
            if kind == "result":
                if not self.ctx.session_id:
                    raise RuntimeError("Missing Antigravity conversation")
                # stderr and stdout have independent transports. A single
                # event-loop yield can miss a denial written before SUCCESS.
                # The CLI stays alive, so waiting for stderr EOF would hang.
                if not failed_tool and not self.denied.is_set():
                    try:
                        await asyncio.wait_for(self.denied.wait(), 0.05)
                    except TimeoutError:
                        pass
                if self.denied.is_set() and not failed_tool:
                    await emit(
                        {
                            "type": "tool_start",
                            "id": "denied",
                            "name": "Antigravity permission",
                        }
                    )
                    await emit(
                        {
                            "type": "tool_end",
                            "id": "denied",
                            "ok": False,
                            "output": "Tool permission denied in headless mode.",
                        }
                    )
                if not streamed and data.get("response"):
                    await emit({"type": "text", "delta": data["response"]})
                return
            if kind != "step_update":
                continue
            if data.get("step_type") == "agent_response" and data.get("text_delta"):
                streamed = True
                await emit({"type": "text", "delta": data["text_delta"]})
            elif data.get("step_type") == "tool":
                key = str(data["step_index"])
                if key in finished:
                    continue
                info = data.get("tool_info")
                if not isinstance(info, dict):
                    info = {}
                name = data.get("tool_name") or info.get("name") or tools.get(key)
                details = dict(id=key, name=name, parameters=info.get("parameters"))
                if key not in tools:
                    await emit(dict(type="tool_start", **details))
                elif data.get("state") == "ACTIVE" and (details["parameters"] or name != tools[key]):
                    await emit(dict(type="tool_update", **details))
                tools[key] = name
                if data.get("state") in ("DONE", "ERROR", "FAILED"):
                    error = info.get("error") or data["state"] != "DONE"
                    finished.add(key)
                    output = info.get("output", "")
                    # Some agy builds return DONE even when the PTY failed to start.
                    launch_failed = name == "run_command" and isinstance(output, str) and output.startswith("Command failed to run: ")
                    error = error or launch_failed
                    failed_tool |= bool(error)
                    seconds = data.get("duration_seconds")
                    duration = round(seconds * 1000) if type(seconds) in (float, int) and 0 <= seconds < 1e9 else None
                    await emit(
                        {
                            "type": "tool_end",
                            **details,
                            "ok": not error,
                            "durationMs": duration,
                            "exitCode": exit_code(info, data),
                            "output": ("Antigravity could not start the command." if launch_failed
                                       else "Antigravity tool failed" if error else output),
                        }
                    )


class SDKBackend(InputProcess):
    capabilities = frozenset({"resume", "approve", "steer", "queue"})

    async def steer(self, prompt: str) -> None:
        await self.send({"type": "steer", "prompt": prompt})

    def arguments(self):
        import shutil

        node = shutil.which("node", path=self.ctx.env.get("PATH", ""))
        if not node:
            raise RuntimeError("Node.js is required for this backend")
        if self.ctx.agent == "claude" and self.ctx.env.get("TMPDIR"):
            self.ctx.env.setdefault("CLAUDE_CODE_TMPDIR", self.ctx.env["TMPDIR"])
        bridge = SDK.with_name("copilot.mjs") if self.ctx.agent == "copilot" else SDK
        return [node, str(bridge)]

    async def run(self, prompt, emit, approve):
        await self.begin_input()
        try:
            await self.send(
                {
                    "type": "start",
                    "agent": self.ctx.agent,
                    "command": self.ctx.command,
                    "cwd": str(self.ctx.cwd),
                    "model": self.ctx.model,
                    **(
                        {"effort": self.ctx.options["_effort"]}
                        if self.ctx.options.get("_effort")
                        in TRANSPORT_LEVELS.get(self.ctx.agent, ())
                        else {}
                    ),
                    "session": self.ctx.session_id,
                    "prompt": prompt,
                }
            )
            async for e in self.records():
                t = e.get("type")
                if t == "approval":
                    allowed = await approve(
                        {"command": e.get("command", ""), "reason": e.get("reason", "")}
                    )
                    await self.send(
                        {"type": "decision", "id": e["id"], "allow": allowed}
                    )
                elif t == "done":
                    if e.get("code") == "login_required":
                        raise LoginRequired()
                    if not e.get("ok"):
                        raise RuntimeError("Native SDK reported an error")
                    return
                elif t in {
                    "session",
                    "text",
                    "progress",
                    "tool_start",
                    "tool_delta",
                    "tool_end",
                }:
                    await emit(e)
            raise RuntimeError("Native SDK exited before completing the turn")
        finally:
            await self.cancel()


class Copilot(SDKBackend):
    """Copilot owns its official runtime and uses the common private JSONL bridge."""

    capabilities = frozenset({"resume", "approve", "steer", "queue"})
