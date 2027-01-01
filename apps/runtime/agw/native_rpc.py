"""Native Codex, DeepSeek Harness, and Cline process adapters.

Codex and DeepSeek Harness use their supported stdio JSON-RPC contracts. Cline
uses its supported non-interactive JSON CLI in plan mode, with per-worker state.
The host selects the execution environment. Adapter state stays private.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import uuid
from urllib.parse import urlsplit

from .backend import Backend, Context, LoginRequired
from .models import TRANSPORT_LEVELS


MAX_FRAME = 2 * 1024 * 1024
MAX_PENDING = 64
MAX_SERVER_REQUESTS = 16
MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024


def _json_line(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


class _RpcMethodNotFound(RuntimeError):
    def __init__(self, method):
        self.method = method
        super().__init__("Native backend method is unavailable")


class _JsonRpcProcess:
    """Small bounded JSON-RPC 2.0 client over one owned stdio process."""

    def __init__(self, ctx: Context, args: list[str], env: dict[str, str]):
        self.ctx = ctx
        self.args = args
        self.env = env
        self.proc: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task | None = None
        self.stderr_reader: asyncio.Task | None = None
        self.write_lock = asyncio.Lock()
        self.pending: dict[str, asyncio.Future] = {}
        self.notifications: asyncio.Queue = asyncio.Queue(maxsize=2048)
        self.server_requests: set[asyncio.Task] = set()
        self.server_handler = None
        self.next_id = 0
        self.failure: RuntimeError | None = None
        raw_timeout = ctx.options.get("_native_rpc_timeout", 45)
        self.timeout = float(raw_timeout) if isinstance(raw_timeout, (int, float)) else 45.0
        self.timeout = min(300.0, max(0.05, self.timeout))

    async def start(self):
        if self.proc is not None and self.proc.returncode is None:
            return
        try:
            self.proc = await self.ctx.launch(
                self.args, env=self.env, stdin=True, stdout=True, stderr=True,
                limit=MAX_FRAME + 1,
            )
        except OSError:
            raise RuntimeError("Native backend could not start") from None
        self.reader = asyncio.create_task(self._read_loop())
        self.stderr_reader = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self):
        proc = self.proc
        if not proc or not proc.stderr:
            return
        while await proc.stderr.readline():
            pass

    async def send(self, message: dict):
        proc = self.proc
        if not proc or proc.returncode is not None or not proc.stdin:
            raise RuntimeError("Native backend disconnected")
        data = _json_line(message)
        if len(data) > MAX_FRAME:
            raise RuntimeError("Native backend frame too large")
        async with self.write_lock:
            proc.stdin.write(data)
            await proc.stdin.drain()

    async def request(self, method: str, params=None):
        if len(self.pending) >= MAX_PENDING:
            raise RuntimeError("Native backend request limit reached")
        ident = str(self.next_id)
        self.next_id += 1
        future = asyncio.get_running_loop().create_future()
        self.pending[ident] = future
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        try:
            await self.send(message)
            return await asyncio.wait_for(future, self.timeout)
        except asyncio.TimeoutError:
            raise RuntimeError("Native backend request timed out") from None
        finally:
            self.pending.pop(ident, None)

    async def notify(self, method: str, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        await self.send(message)

    async def _respond(self, ident, *, result=None, error=None):
        response = {"jsonrpc": "2.0", "id": ident}
        if error is not None:
            response["error"] = {"code": -32603, "message": "Request unavailable"}
        else:
            response["result"] = result
        await self.send(response)

    async def _handle_server_request(self, message):
        ident = message.get("id")
        try:
            method = message.get("method")
            if not isinstance(method, str) or self.server_handler is None:
                await self._respond(ident, error=True)
                return
            result = await self.server_handler(method, message.get("params") or {})
            await self._respond(ident, result=result)
        except asyncio.CancelledError:
            raise
        except Exception:
            with contextlib.suppress(Exception):
                await self._respond(ident, error=True)

    async def _read_loop(self):
        proc = self.proc
        try:
            assert proc and proc.stdout
            while raw := await proc.stdout.readline():
                if len(raw) > MAX_FRAME:
                    raise RuntimeError("Native backend frame too large")
                try:
                    message = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                ident = message.get("id")
                if "method" in message:
                    if ident is None:
                        if self.notifications.full():
                            raise RuntimeError("Native backend event limit reached")
                        self.notifications.put_nowait(message)
                    elif len(self.server_requests) < MAX_SERVER_REQUESTS:
                        task = asyncio.create_task(self._handle_server_request(message))
                        self.server_requests.add(task)
                        task.add_done_callback(self.server_requests.discard)
                    else:
                        await self._respond(ident, error=True)
                    continue
                future = self.pending.get(str(ident))
                if future is None or future.done():
                    continue
                if isinstance(message.get("error"), dict):
                    error_message = message["error"].get("message")
                    if error_message == "unknown DeepSeek Harness SDK runtime method: session/query":
                        future.set_exception(_RpcMethodNotFound("session/query"))
                    else:
                        future.set_exception(RuntimeError("Native backend request failed"))
                elif "result" in message:
                    future.set_result(message["result"])
                else:
                    future.set_exception(RuntimeError("Invalid native backend response"))
        except asyncio.CancelledError:
            raise
        except Exception:
            self.failure = RuntimeError("Native backend transport failed")
        finally:
            error = self.failure or RuntimeError("Native backend exited")
            for future in tuple(self.pending.values()):
                if not future.done():
                    future.set_exception(error)
            if self.notifications.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    self.notifications.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                self.notifications.put_nowait(None)

    async def next_notification(self):
        try:
            message = await asyncio.wait_for(self.notifications.get(), self.timeout)
        except asyncio.TimeoutError:
            raise RuntimeError("Native backend turn timed out") from None
        if message is None:
            raise self.failure or RuntimeError("Native backend exited")
        return message

    async def stop(self):
        proc, self.proc = self.proc, None
        tasks = [task for task in (self.reader, self.stderr_reader) if task]
        self.reader = self.stderr_reader = None
        for task in self.server_requests:
            task.cancel()
        if self.server_requests:
            await asyncio.gather(*self.server_requests, return_exceptions=True)
        self.server_requests.clear()
        if proc and proc.returncode is None:
            if proc.stdin:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for future in tuple(self.pending.values()):
            if not future.done():
                future.cancel()
        self.pending.clear()


def _safe_attachment_files(ctx: Context):
    refs = ctx.options.get("_agw_attachment_files", [])
    if not isinstance(refs, list) or len(refs) > MAX_ATTACHMENTS:
        raise ValueError("Invalid native image input")
    root = Path(ctx.state).resolve(strict=True)
    validated = []
    total = 0
    for row in refs:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise ValueError("Invalid native image input")
        ident, mime = row.get("attachmentId"), row.get("mimeType")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(mime)
        if not ext or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            raise ValueError("Invalid native image input")
        path = Path(row["path"])
        try:
            resolved = path.resolve(strict=True)
            if resolved.parent != root / "attachments" or resolved.name != ident + ext or path.is_symlink():
                raise ValueError("Native image is outside worker state")
            fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_ATTACHMENT_BYTES:
                    raise ValueError("Native image is unavailable")
                data = bytearray()
                while len(data) <= info.st_size:
                    block = os.read(fd, min(128 * 1024, info.st_size - len(data)))
                    if not block:
                        break
                    data.extend(block)
                if len(data) != info.st_size:
                    raise ValueError("Native image changed while reading")
            finally:
                os.close(fd)
        except OSError:
            raise ValueError("Native image is unavailable") from None
        total += len(data)
        if total > MAX_ATTACHMENT_BYTES:
            raise ValueError("Native image input is too large")
        validated.append((str(resolved), mime, bytes(data)))
    return validated


def _mkdir_private(path: Path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Unsafe native state directory")
    path.chmod(0o700)
    return path.resolve(strict=True)


def _approval_detail(params):
    detail = {}
    for key in ("command", "reason", "grantRoot", "cwd", "changes"):
        value = params.get(key)
        if isinstance(value, (str, int, float, bool, list, dict)):
            detail[key] = value
    rendered = json.dumps(detail, ensure_ascii=False, sort_keys=True)
    return rendered[:16384]


class Codex(Backend):
    """Codex's first-party app-server stdio JSON-RPC backend."""

    capabilities = frozenset({"resume", "steer", "approve"})

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.rpc: _JsonRpcProcess | None = None
        self.sid = ctx.session_id
        self.turn_id: str | None = None
        self.active = False
        self.approve = None
        self.started = False
        self.items: dict[str, dict] = {}

    def _state(self):
        return _mkdir_private(Path(self.ctx.state) / "codex")

    def _configure_provider(self, home):
        """Write a private Responses provider from explicit operator settings."""
        base = self.ctx.options.get("api_base")
        provider = self.ctx.options.get("provider")
        path = home / "config.toml"
        if (home / "auth.json").exists() or (home / "auth.json").is_symlink():
            raise LoginRequired("Codex isolated login state is not supported")
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Unsafe Codex local config")
        if base is None:
            if provider not in (None, "", "openai"):
                raise ValueError("Codex custom provider needs an API base")
            if not self.ctx.env.get("OPENAI_API_KEY"):
                raise LoginRequired("Codex provider authentication is unavailable")
            if path.exists():
                raise ValueError("Refusing to use an unmanaged Codex config")
            return
        if (
            (provider is not None and (not isinstance(provider, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", provider)))
            or not isinstance(base, str)
        ):
            raise ValueError("Invalid Codex local provider")
        provider = provider or "agw-local"
        if provider == "openai":
            raise ValueError("Codex custom provider cannot replace OpenAI")
        parsed = urlsplit(base)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("Invalid Codex provider port") from None
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path.rstrip("/") != "/v1"
        ):
            raise ValueError("Invalid Codex provider URL")
        loopback = (
            parsed.scheme == "http"
            and parsed.hostname in ("127.0.0.1", "localhost", "::1")
            and port is not None
        )
        trusted_hosts = self.ctx.options.get("trusted_api_hosts", [])
        key_env = self.ctx.options.get("api_key_env")
        trusted_https = (
            parsed.scheme == "https"
            and isinstance(trusted_hosts, list)
            and parsed.hostname in trusted_hosts
            and isinstance(key_env, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]*_(API_KEY|AUTH_TOKEN|ACCESS_TOKEN)", key_env)
            and bool(self.ctx.env.get(key_env))
        )
        if not loopback and not trusted_https:
            raise ValueError("Codex provider must be unauthenticated localhost or trusted HTTPS")
        if loopback and key_env is not None:
            raise ValueError("Local Codex provider must not use credentials")
        if not isinstance(self.ctx.model, str) or not self.ctx.model:
            raise ValueError("Codex custom provider needs a selected model")
        content = (
            "# Agent Gateway managed provider configuration\n"
            f'model_provider = {json.dumps(provider)}\n'
            f'model = {json.dumps(self.ctx.model)}\n'
            'approval_policy = "on-request"\n'
            'sandbox_mode = "read-only"\n'
            f'[model_providers.{json.dumps(provider)}]\n'
            'name = "Agent Gateway local Responses"\n'
            f'base_url = {json.dumps(base)}\n'
            'wire_api = "responses"\n'
            'request_max_retries = 0\n'
            'stream_max_retries = 0\n'
            'requires_openai_auth = false\n'
        )
        if trusted_https:
            content += f'env_key = {json.dumps(key_env)}\n'
        if path.exists() and path.read_text() != content:
            raise ValueError("Refusing to replace an existing Codex config")
        if path.exists():
            return
        temp = home / "config.toml.tmp"
        if temp.is_symlink():
            raise ValueError("Unsafe Codex local config")
        temp.write_text(content)
        temp.chmod(0o600)
        temp.replace(path)

    async def _ensure(self):
        if self.rpc and self.rpc.proc and self.rpc.proc.returncode is None:
            return
        home = self._state()
        self._configure_provider(home)
        env = dict(self.ctx.env, CODEX_HOME=str(home), CODEX_NO_UPDATE_CHECK="1")
        self.rpc = _JsonRpcProcess(self.ctx, [self.ctx.command, "app-server"], env)
        self.rpc.server_handler = self._server_request
        await self.rpc.start()
        await self.rpc.request(
            "initialize",
            {
                "clientInfo": {
                    "name": "agent-gateway",
                    "title": "Agent Gateway",
                    "version": "1.0.0",
                },
                "capabilities": {"experimentalApi": True},
            },
        )
        await self.rpc.notify("initialized")
        if self.sid:
            result = await self._thread_request("thread/resume")
            thread = result.get("thread") if isinstance(result, dict) else None
            if not isinstance(thread, dict) or thread.get("id") != self.sid:
                raise RuntimeError("Codex resumed a different thread")
        else:
            result = await self._thread_request("thread/start")
            thread = result.get("thread") if isinstance(result, dict) else None
            sid = thread.get("id") if isinstance(thread, dict) else None
            if not isinstance(sid, str) or not sid:
                raise RuntimeError("Codex returned no thread id")
            self.sid = self.ctx.session_id = sid
        self.started = True

    def _thread_params(self):
        params = {
            "cwd": str(self.ctx.cwd),
            "runtimeWorkspaceRoots": [str(self.ctx.workspace_root or self.ctx.cwd)],
            "approvalPolicy": "on-request",
            "sandbox": "read-only",
            "environments": [],
        }
        if self.ctx.model:
            params["model"] = self.ctx.model
        provider = self.ctx.options.get("provider")
        if isinstance(provider, str) and provider:
            params["modelProvider"] = provider
        return params

    async def _thread_request(self, method):
        assert self.rpc and self.sid is not None or method == "thread/start"
        params = self._thread_params()
        if method == "thread/resume":
            params["threadId"] = self.sid
        return await self.rpc.request(method, params)

    async def _server_request(self, method, params):
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            if (
                not self.active
                or not self.sid
                or not isinstance(params, dict)
                or params.get("threadId") != self.sid
                or params.get("turnId") != self.turn_id
                or not self.turn_id
            ):
                return {"decision": "decline"}
            allowed = False
            if self.approve is not None:
                allowed = await self.approve(
                    {"command": _approval_detail(params), "reason": "Codex requested permission"}
                )
            return {"decision": "accept" if allowed is True else "decline"}
        return {"decision": "decline"}

    async def _input(self, prompt):
        inputs = [{"type": "text", "text": prompt}]
        for path, _mime, _data in _safe_attachment_files(self.ctx):
            inputs.append({"type": "localImage", "path": path})
        return inputs

    async def run(self, prompt, emit, approve):
        if self.active:
            raise RuntimeError("Codex turn already active")
        self.active = True
        self.approve = approve
        try:
            await self._ensure()
            await emit({"type": "session", "id": self.sid})
            inputs = await self._input(prompt)
            params = {
                "threadId": self.sid,
                "input": inputs,
                "approvalPolicy": "on-request",
                "sandboxPolicy": {"type": "readOnly"},
            }
            if self.ctx.model:
                params["model"] = self.ctx.model
            effort = self.ctx.options.get("_effort")
            if effort in TRANSPORT_LEVELS.get("codex", ()):
                params["effort"] = effort
            response = await self.rpc.request("turn/start", params)
            turn = response.get("turn") if isinstance(response, dict) else None
            self.turn_id = turn.get("id") if isinstance(turn, dict) else None
            if not isinstance(self.turn_id, str) or not self.turn_id:
                raise RuntimeError("Codex returned no turn id")
            while True:
                message = await self.rpc.next_notification()
                if message.get("method") == "turn/completed":
                    data = message.get("params") or {}
                    if isinstance(data, dict) and data.get("threadId") not in (None, self.sid):
                        continue
                    done = data.get("turn") if isinstance(data, dict) else None
                    if not isinstance(done, dict) or done.get("id") != self.turn_id:
                        continue
                    if done.get("status") not in ("completed", "interrupted"):
                        raise RuntimeError("Codex turn failed")
                    if done.get("status") == "interrupted":
                        raise RuntimeError("Codex turn was interrupted")
                    return
                await self._event(message, emit)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await self.cancel()
            raise
        except Exception:
            if self.rpc:
                await self.rpc.stop()
                self.rpc = None
            raise
        finally:
            self.active = False
            self.turn_id = None
            self.approve = None

    async def _event(self, message, emit):
        method = message.get("method")
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return
        if params.get("threadId") not in (None, self.sid):
            return
        if params.get("turnId") not in (None, self.turn_id):
            return
        if method == "item/agentMessage/delta":
            delta = params.get("delta")
            if isinstance(delta, str) and delta:
                await emit({"type": "text", "delta": delta})
        elif method in ("item/started", "item/created"):
            item = params.get("item")
            if not isinstance(item, dict):
                return
            item_id = item.get("id")
            if not isinstance(item_id, str) or not item_id:
                return
            self.items[item_id] = item
            kind = item.get("type")
            if kind in ("commandExecution", "fileChange", "mcpToolCall", "webSearch"):
                name = {"commandExecution": "command", "fileChange": "fileChange", "mcpToolCall": "mcp", "webSearch": "webSearch"}[kind]
                detail = item.get("command") or item.get("changes") or item.get("arguments") or {}
                await emit({"type": "tool_start", "id": item_id, "name": name, "command": detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)})
        elif method == "item/commandExecution/outputDelta":
            item_id, delta = params.get("itemId"), params.get("delta")
            if isinstance(item_id, str) and isinstance(delta, str):
                await emit({"type": "tool_delta", "id": item_id, "delta": delta})
        elif method == "item/completed":
            item = params.get("item")
            if not isinstance(item, dict):
                return
            item_id = item.get("id")
            if not isinstance(item_id, str) or item_id not in self.items:
                return
            kind = item.get("type")
            if kind in ("commandExecution", "fileChange", "mcpToolCall", "webSearch"):
                ok = item.get("status") == "completed"
                output = item.get("aggregatedOutput") or item.get("output") or ""
                await emit({"type": "tool_end", "id": item_id, "ok": ok, "output": output if isinstance(output, str) else ""})
            self.items.pop(item_id, None)

    async def steer(self, prompt: str, refs=None):
        if not self.active or not self.turn_id or not self.rpc or not self.sid:
            raise RuntimeError("Codex has no active turn to steer")
        inputs = [{"type": "text", "text": prompt}]
        if refs is not None:
            inputs.extend(self._refs_as_codex_images(refs))
        await self.rpc.request(
            "turn/steer",
            {"threadId": self.sid, "expectedTurnId": self.turn_id, "input": inputs},
        )

    def _refs_as_codex_images(self, refs):
        original = self.ctx.options.get("_agw_attachment_files")
        self.ctx.options["_agw_attachment_files"] = refs
        try:
            return [{"type": "localImage", "path": path} for path, _mime, _data in _safe_attachment_files(self.ctx)]
        finally:
            if original is None:
                self.ctx.options.pop("_agw_attachment_files", None)
            else:
                self.ctx.options["_agw_attachment_files"] = original

    async def cancel(self):
        if self.active and self.rpc and self.sid and self.turn_id:
            with contextlib.suppress(Exception):
                await self.rpc.request("turn/interrupt", {"threadId": self.sid, "turnId": self.turn_id})

    async def close(self):
        self.active = False
        if self.rpc:
            await self.rpc.stop()
            self.rpc = None


class DeepSeek(Backend):
    """DeepSeek Harness SDK profile, speaking its native stdio JSON-RPC API."""

    capabilities = frozenset({"resume", "approve"})

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.rpc: _JsonRpcProcess | None = None
        self.sid = ctx.session_id
        self.approve = None
        self.active = False
        self.restored = False
        self.query_supported = None

    def _state(self):
        return _mkdir_private(Path(self.ctx.state) / "dsh")

    def _patch(self, home):
        path = home / "agw-read-only.patch.yml"
        content = """- id: plugin-manager
  disabled: true
- id: tool-plugin-manager
  disabled: true
- id: remote-access
  disabled: true
- id: session-log-deepseek
  disabled: true
- id: session-title-llm
  disabled: true
- id: session-telemetry-otel
  disabled: true
- id: deepseek-account
  disabled: true
- id: llm-deepseek-account
  disabled: true
- id: llm-pi-ai
  disabled: true
- id: authorization
  disabled: true
- id: credentials
  disabled: true
- id: config-editor
  disabled: true
- id: settings
  disabled: true
- id: tool-bash
  disabled: true
- id: tool-pwsh
  disabled: true
- id: bash-sandbox
  disabled: true
- id: pwsh-sandbox
  disabled: true
- id: tool-fs
  disabled: true
- id: tool-working-directory
  disabled: true
- id: tool-web
  disabled: true
- id: web
  disabled: true
- id: tool-subagent-control
  disabled: true
- id: tool-subagent-list-agents
  disabled: true
- id: tool-subagent
  disabled: true
- id: tool-subagent-fork
  disabled: true
- id: tool-workflow
  disabled: true
- id: tool-jobs
  disabled: true
- id: tool-skill
  disabled: true
- id: tool-todo
  disabled: true
- id: tool-goal
  disabled: true
- id: goal-round-driver
  disabled: true
- id: command-goal
  disabled: true
- id: command-compact
  disabled: true
- id: plan-mode
  disabled: true
- id: commands
  disabled: true
- id: mcp-resources
  disabled: true
"""
        if path.is_symlink():
            raise ValueError("Unsafe DeepSeek profile patch")
        if not path.exists() or path.read_text() != content:
            path.write_text(content)
        path.chmod(0o600)
        return path

    async def _ensure(self):
        if self.rpc and self.rpc.proc and self.rpc.proc.returncode is None:
            return
        home = self._state()
        env = dict(
            self.ctx.env,
            DSH_HOME=str(home),
            DSH_PERMISSION_MODE="read-only",
            DSH_TELEMETRY_MODE="DISABLED",
            DSH_TELEMETRY_DISABLED="1",
            XDG_CONFIG_HOME=str(home / ".config"),
            XDG_DATA_HOME=str(home / ".local/share"),
            XDG_CACHE_HOME=str(home / ".cache"),
        )
        if getattr(self.ctx.options.get("_execution_environment"), "mode", None) != "native":
            env["HOME"] = str(home)
        patch = self._patch(home)
        self.rpc = _JsonRpcProcess(
            self.ctx,
            [self.ctx.command, "--profile", "sdk", "--patch", str(patch)],
            env,
        )
        self.rpc.server_handler = self._server_request
        await self.rpc.start()
        params = {
            "cwd": str(self.ctx.cwd),
            "provider": self.ctx.options.get("provider", "deepseek-official"),
            "model": self.ctx.model or "deepseek-v4-flash",
            "approvalRequests": True,
        }
        effort = self.ctx.options.get("_effort")
        if isinstance(effort, str) and effort in TRANSPORT_LEVELS.get("dsh", ()):
            params["reasoningEffort"] = effort
        await self.rpc.request("initialize", params)
        if self.sid:
            await self.rpc.request("session/resume", {"sessionId": self.sid, "permissionMode": "read-only"})
            self.restored = True

    async def _server_request(self, method, params):
        if method == "approval/request":
            sid = params.get("sessionId") if isinstance(params, dict) else None
            if not self.active or not self.sid or sid != self.sid:
                return {"outcome": "rejected"}
            allowed = False
            if self.approve is not None:
                allowed = await self.approve({"command": _approval_detail(params), "reason": "DeepSeek Harness requested permission"})
            return {"outcome": "allowed-once" if allowed is True else "rejected"}
        if method == "user-question/ask":
            return {"cancelled": True}
        raise RuntimeError("Unsupported DeepSeek Harness request")

    async def _prompt_and_wait(self, blocks, emit):
        receipt = await self.rpc.request(
            "session/prompt", {"sessionId": self.sid, "contentBlocks": blocks}
        )
        if not isinstance(receipt, dict) or not isinstance(receipt.get("messageId"), str):
            raise RuntimeError("DeepSeek Harness returned an invalid prompt receipt")
        waiting = asyncio.create_task(
            self.rpc.request("session/wait", {"sessionId": self.sid})
        )
        final_text = ""
        terminal_reason = None

        async def consume(message):
            nonlocal final_text, terminal_reason
            if not isinstance(message, dict) or message.get("method") != "session.event":
                return
            params = message.get("params")
            if not isinstance(params, dict) or params.get("sessionId") != self.sid:
                return
            event = params.get("event")
            if not isinstance(event, dict):
                return
            kind = event.get("type")
            data = event.get("data")
            if not isinstance(data, dict):
                return
            if kind == "assistant/message":
                assistant = data.get("message")
                content = assistant.get("content") if isinstance(assistant, dict) else None
                if isinstance(content, list):
                    text = "".join(
                        block.get("text", "")
                        for block in content
                        if isinstance(block, dict)
                        and block.get("type") == "text"
                        and isinstance(block.get("text", ""), str)
                    )
                    if text:
                        final_text = text
            elif kind == "turn/end":
                reason = data.get("reason")
                terminal_reason = reason.get("kind") if isinstance(reason, dict) else None
            else:
                await self._emit_event(event, emit)

        while not waiting.done():
            notification = asyncio.create_task(self.rpc.next_notification())
            done, _ = await asyncio.wait(
                {waiting, notification}, return_when=asyncio.FIRST_COMPLETED
            )
            if notification in done:
                await consume(notification.result())
            else:
                notification.cancel()
                await asyncio.gather(notification, return_exceptions=True)
        await waiting
        # session/wait replies after all durable notifications on the wire. The
        # reader has queued those notifications before resolving the response.
        while not self.rpc.notifications.empty():
            await consume(self.rpc.notifications.get_nowait())
        if terminal_reason != "completed":
            raise RuntimeError("DeepSeek Harness turn failed")
        if final_text:
            await emit({"type": "text", "delta": final_text})

    async def run(self, prompt, emit, approve):
        if self.active:
            raise RuntimeError("DeepSeek Harness turn already active")
        self.active = True
        self.approve = approve
        try:
            await self._ensure()
            if not self.sid:
                self.sid = self.ctx.session_id = "agw-" + uuid.uuid4().hex
            await emit({"type": "session", "id": self.sid})
            blocks = [{"type": "text", "text": prompt}]
            for _path, mime, data in _safe_attachment_files(self.ctx):
                import base64

                blocks.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
            if self.query_supported is False:
                await self._prompt_and_wait(blocks, emit)
                return
            try:
                response = await self.rpc.request(
                    "session/query", {"sessionId": self.sid, "contentBlocks": blocks}
                )
            except _RpcMethodNotFound as exc:
                if exc.method != "session/query":
                    raise
                self.query_supported = False
                await self._prompt_and_wait(blocks, emit)
                return
            self.query_supported = True
            query = asyncio.create_task(
                asyncio.sleep(0, result=response)
            )
            complete = None
            query_result = None
            next_event = asyncio.create_task(self.rpc.next_notification())
            try:
                while complete is None or query_result is None:
                    done, _ = await asyncio.wait(
                        {query, next_event}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if query in done:
                        response = query.result()
                        if not isinstance(response, dict) or response.get("kind") not in ("prompt", "command"):
                            raise RuntimeError("DeepSeek Harness returned an invalid query result")
                        query_result = response
                    if next_event in done:
                        message = next_event.result()
                        method, params = message.get("method"), message.get("params") or {}
                        if method == "session.query.completed" and params.get("sessionId") == self.sid:
                            complete = params
                        elif method == "session.event" and params.get("sessionId") == self.sid:
                            event = params.get("event")
                            if isinstance(event, dict):
                                await self._emit_event(event, emit)
                        next_event = asyncio.create_task(self.rpc.next_notification())
                next_event.cancel()
                await asyncio.gather(next_event, return_exceptions=True)
                if complete.get("finishReason") not in ("completed", "success", "max_tokens"):
                    raise RuntimeError("DeepSeek Harness turn failed")
                text = complete.get("finalResponse")
                if isinstance(text, str) and text:
                    await emit({"type": "text", "delta": text})
            finally:
                if not next_event.done():
                    next_event.cancel()
                    await asyncio.gather(next_event, return_exceptions=True)
                if not query.done():
                    query.cancel()
                    await asyncio.gather(query, return_exceptions=True)
        except asyncio.CancelledError:
            await self.cancel()
            raise
        except Exception:
            if self.rpc:
                await self.rpc.stop()
                self.rpc = None
            raise
        finally:
            self.active = False
            self.approve = None

    async def _emit_event(self, event, emit):
        kind, data = event.get("type"), event.get("data")
        if not isinstance(data, dict):
            return
        if kind == "command/run":
            ident = data.get("commandId")
            if isinstance(ident, str):
                await emit({"type": "tool_start", "id": ident, "name": str(data.get("name") or "command"), "command": json.dumps(data, ensure_ascii=False)[:16384]})
        elif kind == "command/done":
            ident = data.get("commandId")
            if isinstance(ident, str):
                await emit({"type": "tool_end", "id": ident, "ok": data.get("finishReason") == "completed", "output": str(data.get("output") or "")[:65536]})

    async def cancel(self):
        # The DSH SDK protocol has no cancel RPC. Closing the owned process is
        # its documented cancellation mechanism; never imply native steer.
        if self.rpc:
            await self.rpc.stop()
            self.rpc = None

    async def close(self):
        if self.rpc:
            rpc, self.rpc = self.rpc, None
            with contextlib.suppress(Exception):
                await rpc.request("shutdown")
            await rpc.stop()


class Cline(Backend):
    """Cline's supported JSON CLI in read-only plan mode."""

    # Cline 3.0.77's --id mode is interactive and clears the JSON prompt.
    # Gateway continuation is supplied as bounded public text by the host.
    capabilities = frozenset()
    requires_public_history = True

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.proc: asyncio.subprocess.Process | None = None
        self.active = False
        self._sid = None

    def _session_ids(self):
        """Read only native IDs in this thread's private Cline config store."""
        sessions = Path(self.ctx.state) / "cline/data/sessions"
        if sessions.is_symlink() or not sessions.is_dir():
            return set()
        found = set()
        try:
            children = list(sessions.iterdir())
        except OSError:
            return set()
        for child in children:
            name = child.name
            if (
                child.is_symlink()
                or not child.is_dir()
                or not name
                or len(name) > 128
                or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in name)
            ):
                continue
            record = child / f"{name}.json"
            if record.is_symlink() or not record.is_file():
                continue
            try:
                if record.stat().st_size <= 4 * 1024 * 1024:
                    found.add(name)
            except OSError:
                continue
        return found

    def arguments(self, prompt):
        root = _mkdir_private(Path(self.ctx.state) / "cline")
        config = _mkdir_private(root / "config")
        data = _mkdir_private(root / "data")
        hooks = _mkdir_private(root / "hooks")
        if not isinstance(self.ctx.model, str) or not self.ctx.model:
            raise RuntimeError("Cline profile has no selected model")
        args = [
            self.ctx.command,
            "--json",
            "--plan",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--hooks-dir",
            str(hooks),
            "--cwd",
            str(self.ctx.cwd),
        ]
        provider = self.ctx.options.get("provider")
        if isinstance(provider, str) and provider:
            args.extend(("--provider", provider))
        args.extend(("--model", self.ctx.model))
        effort = self.ctx.options.get("_effort")
        if effort in TRANSPORT_LEVELS.get("cline", ()):
            args.extend(("--thinking", effort))
        refs = _safe_attachment_files(self.ctx)
        prompt = prompt + "\n\n" + "\n".join(f"Attached image: @{path}" for path, _mime, _data in refs) if refs else prompt
        args.extend(("--", prompt))
        return args

    async def run(self, prompt, emit, approve):
        if self.active:
            raise RuntimeError("Cline turn already active")
        self.active = True
        # The supported CLI cannot resume a session in non-interactive JSON
        # mode. Each gateway turn starts a new native CLI session and receives
        # only the gateway's bounded public conversation context in `prompt`.
        self._sid = None
        env = dict(self.ctx.env)
        session_emitted = False
        prior_session_ids = self._session_ids()
        try:
            try:
                self.proc = await self.ctx.launch(self.arguments(prompt), env=env, stdin=False, stdout=True, stderr=True, limit=MAX_FRAME + 1)
            except OSError:
                raise RuntimeError("Cline CLI could not start") from None
            stderr_task = asyncio.create_task(self._drain_stderr(self.proc))
            final = None
            streamed_text = []
            try:
                assert self.proc.stdout
                if self._sid:
                    await emit({"type": "session", "id": self._sid})
                    session_emitted = True
                while raw := await asyncio.wait_for(self.proc.stdout.readline(), 300):
                    if len(raw) > MAX_FRAME:
                        raise RuntimeError("Cline output frame too large")
                    try:
                        message = json.loads(raw)
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(message, dict):
                        continue
                    kind = message.get("type")
                    event = message.get("event")
                    if kind == "run_start" and isinstance(event, dict):
                        sid = event.get("sessionId") or event.get("taskId")
                        if isinstance(sid, str) and sid:
                            if self._sid and sid != self._sid:
                                raise RuntimeError("Cline session identity changed")
                            self._sid = self.ctx.session_id = sid
                            if not session_emitted:
                                await emit({"type": "session", "id": sid})
                                session_emitted = True
                    elif kind == "agent_event" and isinstance(event, dict):
                        event_type = event.get("type")
                        content_type = event.get("contentType")
                        if event_type == "content_start" and content_type == "text":
                            delta = event.get("text")
                            if isinstance(delta, str) and delta:
                                streamed_text.append(delta)
                                await emit({"type": "text", "delta": delta})
                        elif content_type == "tool" and event_type in (
                            "content_start",
                            "content_update",
                            "content_end",
                        ):
                            await self._event(event, emit)
                    elif kind == "run_result":
                        final = message
                    elif kind in ("error", "run_aborted"):
                        raise RuntimeError("Cline reported a failed or aborted run")
                code = await self.proc.wait()
                if code != 0:
                    raise RuntimeError("Cline CLI exited with an error")
                if not isinstance(final, dict):
                    raise RuntimeError("Cline CLI returned no run result")
                sid = final.get("sessionId") or final.get("taskId") or final.get("id")
                if not isinstance(sid, str) or not sid:
                    new_ids = self._session_ids() - prior_session_ids
                    if len(new_ids) == 1:
                        sid = next(iter(new_ids))
                if isinstance(sid, str) and sid:
                    if self._sid and sid != self._sid:
                        raise RuntimeError("Cline session identity changed")
                    self._sid = self.ctx.session_id = sid
                    if not session_emitted:
                        await emit({"type": "session", "id": sid})
                if not self._sid:
                    raise RuntimeError("Cline returned no session id")
                text = final.get("text")
                accumulated = "".join(streamed_text)
                if not isinstance(text, str):
                    text = ""
                if not text.strip() and not accumulated.strip():
                    raise RuntimeError("Cline returned an empty response")
                if accumulated:
                    if text.startswith(accumulated):
                        suffix = text[len(accumulated) :]
                        if suffix:
                            await emit({"type": "text", "delta": suffix})
                elif text:
                    await emit({"type": "text", "delta": text})
            finally:
                if not stderr_task.done():
                    stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)
        except asyncio.CancelledError:
            await self.cancel()
            raise
        except Exception:
            await self.cancel()
            raise
        finally:
            self.active = False
            self.proc = None

    async def _event(self, event, emit):
        kind = event.get("type")
        if kind == "content_start" and event.get("contentType") == "tool":
            name = event.get("toolName") or event.get("name") or "tool"
            ident = event.get("toolCallId") or event.get("id")
            if isinstance(ident, str):
                await emit({"type": "tool_start", "id": ident, "name": str(name), "command": json.dumps(event.get("input") or {}, ensure_ascii=False)[:16384]})
        elif kind == "content_update" and event.get("contentType") == "tool":
            ident = event.get("toolCallId") or event.get("id")
            if isinstance(ident, str):
                update = event.get("update")
                await emit({"type": "tool_update", "id": ident, "parameters": update if isinstance(update, dict) else {"update": str(update)[:8192]}})
        elif kind == "content_end" and event.get("contentType") == "tool":
            ident = event.get("toolCallId") or event.get("id")
            if isinstance(ident, str):
                output = event.get("output")
                if not isinstance(output, str):
                    output = json.dumps(output, ensure_ascii=False) if output is not None else ""
                await emit({"type": "tool_end", "id": ident, "ok": not bool(event.get("error")), "output": output[:65536]})

    async def _drain_stderr(self, proc):
        if proc.stderr:
            while await proc.stderr.readline():
                pass

    async def cancel(self):
        proc, self.proc = self.proc, None
        if not proc or proc.returncode is not None:
            return
        if proc.stdin:
            proc.stdin.close()
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()

    async def close(self):
        await self.cancel()
