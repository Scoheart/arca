"""Private provider API. One instance belongs to exactly one gateway thread."""

from __future__ import annotations
import asyncio
import contextlib
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

Emit = Callable[[dict[str, Any]], Awaitable[None]]
Approve = Callable[[dict[str, Any]], Awaitable[bool]]


@dataclass
class Context:
    agent: str  # backend kind from the local profile
    cwd: Path  # canonical authorized directory
    state: Path  # persistent 0700 per-thread data directory
    command: str  # resolved absolute native executable
    env: dict[
        str, str
    ]  # allowlisted execution environment, never pass os.environ instead
    model: str = ""  # empty means use native default
    session_id: str | None = None  # original native ID on resume
    options: dict[str, Any] = field(default_factory=dict)
    # Use ctx.argv(*argv) around every child command, incl node, python etc.
    prefix: tuple[str, ...] = ()  # execution isolation, no shell
    workspace_root: Path | None = None
    on_stage: Callable[[str], None] | None = field(default=None, repr=False)

    def argv(self, *argv: str) -> list[str]:
        return [*self.prefix, *argv]

    async def launch(
        self,
        args,
        *,
        env=None,
        stdin=True,
        stdout=True,
        stderr=False,
        limit=16 * 1024 * 1024,
    ):
        """Spawn one owned, isolated process group. Never retry outside the sandbox."""
        pipe, null = asyncio.subprocess.PIPE, asyncio.subprocess.DEVNULL
        proc = await asyncio.create_subprocess_exec(
            *self.argv(*args),
            cwd=self.cwd,
            env=self.env if env is None else env,
            stdin=pipe if stdin else null,
            stdout=pipe if stdout else null,
            stderr=pipe if stderr else null,
            start_new_session=True,
            limit=limit,
        )
        if self.on_stage:
            # Diagnostics must never strand a child before its owner sees it.
            with contextlib.suppress(Exception):
                self.on_stage("worker/spawned")
        return proc


class FreehandTurnError(RuntimeError):
    """Never trust a worker's summary or render a provider response."""
    MESSAGES = {
        "context_full": "模型上下文已满，无法继续。请缩短输入或切换到更大窗口，核对已完成的操作后再继续。",
        "compaction_failed": "历史压缩失败，原始记录已保留。请检查模型服务或切换到更大窗口。",
        "session_busy": "该会话正在其他窗口运行，本次消息未发送。请等待当前任务结束。",
        "resume_failed": "无法恢复 Freehand 会话，请检查本机会话目录和工作区。",
        "model_unavailable": "无法连接模型服务，请检查模型是否已启动。",
        "model_rejected": "模型服务拒绝了请求，请检查模型配置和输入格式。",
        "model_auth": "模型服务拒绝了身份验证，请检查模型服务的授权。",
        "stopped_refusal": "模型拒绝了这次请求。",
        "stopped_usage_limit": "模型服务的使用额度已用尽。",
        "stopped_max_cost": "本轮已达到费用上限。",
        "stopped_max_turns": "本轮已达到模型调用次数上限。",
        "empty_reply": "模型连续返回空响应，请检查模型配置。",
        "worker_failed": "Freehand 未能完成本轮。请核对已完成的操作并查看本机网关日志。",
    }

    def __init__(self, reason, status=None):
        self.reason = reason if isinstance(reason, str) and reason in self.MESSAGES else "worker_failed"
        self.status = status if type(status) is int and 400 <= status < 600 else None
        self.retry_after = None
        super().__init__(self.MESSAGES[self.reason])


class ModelRequestError(RuntimeError):
    """Safe, closed set of provider failures. Never render a provider's error body."""

    REASONS = {
        "credential_rate_limit": "Credential service rate limited",
        "quota": "Model quota exhausted",
        "rate_limit": "Model rate limited",
    }

    def __init__(self, status, reason, retry_after=None):
        if (
            type(status) is not int
            or status != 429
            or not isinstance(reason, str)
            or reason not in self.REASONS
        ):
            raise ValueError("Invalid model failure")
        self.status = status
        self.reason = reason
        self.retry_after = (
            retry_after
            if type(retry_after) is int and 0 < retry_after <= 86400
            else None
        )
        super().__init__(self.REASONS[reason])

    def user_message(self):
        if self.reason == "credential_rate_limit":
            message = "Model Gateway 暂时无法从 1Password 读取模型密钥（HTTP 429）。请等待服务账号配额恢复，无需重新登录或配对。"
        elif self.reason == "quota":
            message = "模型服务额度已用尽（HTTP 429）。请检查服务额度或等待恢复。"
        else:
            message = "模型请求受到限流（HTTP 429）。请稍后重试。"
        if self.retry_after:
            message += f"至少等待 {self.retry_after} 秒再试。"
        return message


class ModelCooldown:
    """Respect the server's pause across threads of the same host and model."""

    def __init__(self):
        self.until = {}

    def check(self, model):
        entry = self.until.get(model)
        if entry:
            deadline, reason = entry
            remaining = math.ceil(deadline - time.monotonic())
            if remaining > 0:
                raise ModelRequestError(429, reason, remaining)
            self.until.pop(model)

    def record(self, model, failure):
        if failure.retry_after:
            now = time.monotonic()
            self.until = {k: v for k, v in self.until.items() if v[0] > now}
            deadline = now + failure.retry_after
            if model not in self.until or self.until[model][0] < deadline:
                self.until[model] = (deadline, failure.reason)


class LoginRequired(RuntimeError):
    """Native login is missing. Never relay CLI diagnostics or login URLs."""


class Backend:
    capabilities: frozenset[str] = (
        frozenset()
    )  # resume, steer, approve, queue (only if implemented)

    def __init__(self, ctx: Context):
        self.ctx = ctx

    async def prepare(self, emit: Emit) -> None:
        """Optional startup after admission. No prompts, approvals or model calls."""

    async def run(self, prompt: str, emit: Emit, approve: Approve) -> None:
        """One turn. Await emit(event) for each event:
        {"type":"session","id":native_session_id} before first content, if known.
        {"type":"text","delta":str}, {"type":"progress","text":str},
        {"type":"summary_delta","delta":str}, {"type":"summary_end"} for
        provider-published display text only. Never use raw event payloads.
        {"type":"tool_start","id":str,"name":str,"parameters":dict} or command string,
        {"type":"tool_update","id":str,"parameters":dict} for late metadata,
        {"type":"tool_delta","id":str,"delta":str},
        {"type":"tool_end","id":str,"ok":bool,"output":str} with optional
        exitCode (only if reported by the process) and durationMs.
        Ask with await approve({"command": str, "reason": str}). Never auto-approve.
        Return on success. Raise RuntimeError(safe_message) for failure. No traceback to client.
        """
        raise NotImplementedError

    async def steer(self, prompt: str) -> None:
        raise RuntimeError("This backend cannot steer an active turn")

    async def cancel(self) -> None:
        """Stop owned work and children. Also handle CancelledError in run()."""

    async def close(self) -> None:
        """Dispose owned resources, keep durable native history."""
        await self.cancel()
