"""Native OpenCode, Kilo, Freehand and Kimi adapters. Owned processes only."""

from __future__ import annotations
import asyncio
import contextlib
import json
import os
import re
from pathlib import Path
import secrets
import signal
import socket
import uuid
from urllib.parse import quote, urlsplit

import aiohttp
from .backend import Backend, Context, Emit, Approve, ModelRequestError, FreehandTurnError
from .catalog import create as create
from .gateway_model import gateway_profile, read_gateway_key
from .models import TRANSPORT_LEVELS
from .strata_effort import request_options as strata_options
from .gateway_contracts import OPENAI_ROUTES, FREEHAND_RESPONSES_ROUTES
from .tool_cards import exit_code


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Owned(Backend):
    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.proc: asyncio.subprocess.Process | None = None
        self.tasks: set[asyncio.Task] = set()
        self.active = False
        self.sid = ctx.session_id

    async def spawn(self, argv: list[str], env: dict[str, str], pipe=False):
        self.proc = await self.ctx.launch(
            argv, env=env, stdin=pipe, stdout=pipe, limit=8 * 1024 * 1024
        )

    async def stop(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        if p.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(p.wait(), 4)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
                await p.wait()

    def task(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    async def close(self):
        for t in list(self.tasks):
            t.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)
        await self.stop()


def freehand_options(ctx: Context) -> dict:
    """Allow only validated provider settings and token budgets in worker overrides."""
    opts = {
        k: ctx.options[k]
        for k in ("provider", "model", "api_base", "api_key_env")
        if k in ctx.options
    }
    if ctx.model:
        opts["model"] = ctx.model
    if "provider" in opts and opts["provider"] not in (
        "openai-responses",
        "openai-chat",
        "anthropic",
        "copilot",
    ):
        raise ValueError("Unsupported Freehand provider")
    if "model" in opts and (
        not isinstance(opts["model"], str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,249}", opts["model"])
    ):
        raise ValueError("Invalid Freehand model")
    gateway_host = ctx.options.get("_agw_host_id")
    legacy_marker = "arca_profile_id" in ctx.options
    gateway_target = (
        opts.get("api_base") == "https://ai-gateway.scoheart.com/models/v1"
        and opts.get("provider") in ("openai-chat", "openai-responses")
        and isinstance(opts.get("model"), str)
        and bool(opts.get("model"))
        and "api_key_env" not in opts
    )
    if legacy_marker and not gateway_target:
        raise ValueError("Invalid Gateway model target; check its URL, model, protocol and credential source")
    gateway_requested = gateway_target
    if gateway_requested:
        if not gateway_target or "api_key_env" in opts:
            raise ValueError("Invalid Gateway model target; check its URL, model, protocol and credential source")
        if not gateway_host:
            raise ValueError("Configure Model in Remote for this Freehand host")
        try:
            _, _, protocol_name, bound_model, _, _ = gateway_profile(gateway_host)
        except Exception:
            raise ValueError("Configure Model in Remote for this Freehand host") from None
        required_model = opts.get("model")
        required_protocol = {
            "openai-responses": "openai-responses",
            "openai-chat": "openai-completions",
        }.get(opts.get("provider"))
        if ((required_model and required_model != bound_model)
                or (required_protocol and required_protocol != protocol_name)):
            raise ValueError("Configure Model with the required Freehand model and protocol")
        opts["provider"] = "openai-responses" if protocol_name == "openai-responses" else "openai-chat"
        opts["model"] = bound_model
        # Gateway auth is supplied out of band after verifying this exact binding.
        opts["auth"] = "none"
        if protocol_name == "openai-responses":
            route = OPENAI_ROUTES.get(bound_model)
            if route is None or route.api != "openai-responses" or bound_model not in FREEHAND_RESPONSES_ROUTES:
                raise ValueError("Unsupported Responses binding")
            opts["reasoning_effort"] = ctx.options.get("_effort", "medium")
            opts["mid_turn_steering"] = False
    if "api_key_env" in opts:
        key = opts["api_key_env"]
        if (
            not isinstance(key, str)
            or not re.fullmatch(
                r"[A-Z][A-Z0-9_]*_(API_KEY|AUTH_TOKEN|ACCESS_TOKEN)", key
            )
            or not ctx.env.get(key)
        ):
            raise ValueError("Freehand provider key is unavailable")
        opts["auth"] = "api_key"
    if "api_base" in opts:
        url = urlsplit(str(opts["api_base"]))
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or (
                url.scheme != "https"
                and not (
                    url.scheme == "http"
                    and url.hostname in ("localhost", "127.0.0.1", "::1")
                )
            )
        ):
            raise ValueError("Invalid Freehand API base")
    if ctx.options.get("auth") == "none":
        if (
            "api_key_env" in opts
            or gateway_requested
            or urlsplit(opts.get("api_base", "")).hostname != "127.0.0.1"
            or opts.get("provider") != "openai-chat"
        ):
            raise ValueError("Unauthenticated Freehand requires local OpenAI Chat")
        opts["auth"] = "none"
    spec = ctx.options.get("model_capabilities", {}).get(ctx.model, {})
    for key in ("context_window", "max_output_tokens"):
        if key in ctx.options or key in spec:
            value = spec.get(key, ctx.options.get(key))
            if type(value) is not int or value <= 0:
                raise ValueError("Invalid Freehand token budget")
            opts[key] = value
    if opts.get("provider") == "openai-chat" and "compaction_reserve_tokens" in ctx.options:
        reserve = ctx.options["compaction_reserve_tokens"]
        if (
            type(reserve) is not int
            or "context_window" not in opts
            or "max_output_tokens" not in opts
            or not opts["max_output_tokens"] < reserve < opts["context_window"]
        ):
            raise ValueError("Invalid Freehand compaction reserve")
        opts["compaction"] = {
            "enabled": True,
            "reserve_tokens": reserve,
            "keep_recent_tokens": 20000,
        }
    return opts


class Freehand(Owned):
    capabilities = frozenset({"resume", "steer", "approve", "queue"})
    initializing = False
    bridge = None

    async def stop(self):
        try:
            await super().stop()
        finally:
            if self.bridge:
                await self.bridge.close()
                self.bridge = None

    async def write(self, data):
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("Freehand worker unavailable")
        self.proc.stdin.write((json.dumps(data) + "\n").encode())
        await self.proc.stdin.drain()

    async def prepare(self, emit):
        if self.proc and self.proc.returncode is not None:
            await self.stop()
        if self.proc is not None:
            return
        python = Path(self.ctx.command).resolve().parent / "python"
        if not python.is_file():
            raise RuntimeError("Freehand Python unavailable")
        overrides = freehand_options(self.ctx)
        init = {
            "op": "init",
            "cwd": str(self.ctx.cwd),
            "workspace_root": str(self.ctx.workspace_root or self.ctx.cwd),
            "session_id": self.sid,
            "overrides": overrides,
        }
        if self.ctx.options.get("live_reasoning") is True:
            init["live_reasoning"] = True
        spec = self.ctx.options.get("model_capabilities", {}).get(self.ctx.model, {})
        if "thinking_budgets" in spec:
            init["thinking_budgets"] = spec["thinking_budgets"]
        home = self.ctx.state / "freehand"
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = dict(
            self.ctx.env,
            FREEHAND_HOME=str(home),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
        )
        # The worker imports Freehand while the parent validates the binding.
        # It receives neither credentials nor a prompt on its command line.
        argv = [
            str(python),
            "-I",
            "-B",
            str(Path(__file__).with_name("freehand_worker.py").resolve()),
        ]
        try:
            if self.ctx.prefix[:1] == ("/usr/bin/bwrap",):
                from .linux_worker import ModelBridge, local_port, omni_binding

                self.bridge = ModelBridge()
                argv = await self.bridge.start(local_port(overrides)) + argv
                init["omni_mcp"] = self.ctx.options.get("omni_mcp") is True
                if init["omni_mcp"]:
                    argv = omni_binding() + argv
                    env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
            await self.spawn(argv, env, True)
            if ("_agw_host_id" in self.ctx.options
                    and overrides.get("api_base") == "https://ai-gateway.scoheart.com/models/v1"
                    and overrides.get("provider") in ("openai-chat", "openai-responses")
                    and bool(overrides.get("model")) and "api_key_env" not in overrides):
                init["chat_key"] = await asyncio.to_thread(
                    read_gateway_key,
                    self.ctx.options["_agw_host_id"],
                    "openai-responses" if overrides["provider"] == "openai-responses" else "openai-completions",
                    overrides["model"],
                    overrides["api_base"],
                )
            await emit({"type": "timing", "stage": "worker/configured"})
            await self.write(init)
            self.initializing = True
        except BaseException:
            await self.stop()
            raise

    async def run(self, prompt: str, emit: Emit, approve: Approve):
        if self.active:
            raise RuntimeError("Freehand turn already active")
        self.active = True
        try:
            await self.prepare(emit)
            if not self.initializing:
                await emit({"type": "timing", "stage": "worker/ready"})
            message = {"op": "send", "text": prompt}
            nano = strata_options(self.ctx)
            if nano is not None:
                message["strata"] = nano
            if "_effort" in self.ctx.options:
                message["effort"] = self.ctx.options["_effort"]
            await self.write(message)
            while self.proc and self.proc.stdout:
                line = await self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("Freehand worker stopped")
                event = json.loads(line)
                kind = event.get("type")
                if kind == "session":
                    self.initializing = False
                    self.sid = event["id"]
                    await emit({"type": "timing", "stage": "worker/ready"})
                    await emit(event)
                elif kind == "approval":
                    try:
                        allowed = await approve(
                            {
                                "command": event.get("command", ""),
                                "reason": event.get("reason", ""),
                            }
                        )
                    except BaseException:
                        await self.write(
                            {"op": "approval", "id": event["id"], "allowed": False}
                        )
                        raise
                    await self.write(
                        {
                            "op": "approval",
                            "id": event["id"],
                            "allowed": allowed is True,
                        }
                    )
                elif kind == "_done":
                    if not event.get("ok"):
                        failure = event.get("failure")
                        if isinstance(failure, dict):
                            if failure.get("status") != 429:
                                raise FreehandTurnError(failure.get("reason"), failure.get("status"))
                            raise ModelRequestError(
                                failure.get("status"),
                                failure.get("reason"),
                                failure.get("retry_after"),
                            )
                        raise FreehandTurnError("worker_failed")
                    return
                elif kind == "error":
                    if self.initializing and self.sid:
                        raise FreehandTurnError("resume_failed")
                    raise FreehandTurnError("worker_failed")
                else:
                    await emit(event)
        except BaseException:
            await self.stop()
            raise
        finally:
            self.active = False

    async def steer(self, prompt):
        if not self.active:
            raise RuntimeError("No active Freehand turn")
        await self.write({"op": "send", "text": prompt, "mode": "steer"})

    async def cancel(self):
        if self.proc:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await self.write({"op": "cancel"})
            # A canceled model can take time to unwind. Terminate the owned worker.
            await self.stop()

    async def close(self):
        if self.proc:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await self.write({"op": "close"})
            try:
                await asyncio.wait_for(self.proc.wait(), 2)
            except asyncio.TimeoutError:
                pass
        await super().close()


class HttpNative(Owned):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.http: aiohttp.ClientSession | None = None
        self.base = ""
        self.ws = None

    async def prepare(self, emit):
        # Only initialize the private server. The first session and prompt
        # remain behind the same ordered notification barrier as every CLI.
        await self.start()

    async def request(self, method, path, **kwargs):
        if not self.http:
            raise RuntimeError("Native service unavailable")
        async with self.http.request(method, self.base + path, **kwargs) as r:
            if r.status >= 400:
                raise RuntimeError("Native service request failed")
            if r.status == 204:
                return None
            raw = await r.read()
            data = json.loads(raw) if raw else None
            if isinstance(data, dict) and data.get("error"):
                raise RuntimeError("Native service request failed")
            return data

    async def ready(self, path):
        for _ in range(150):
            if not self.proc or self.proc.returncode is not None:
                break
            try:
                await self.request("GET", path, timeout=aiohttp.ClientTimeout(total=1))
                return
            except (
                aiohttp.ClientError,
                asyncio.TimeoutError,
                RuntimeError,
                ValueError,
            ):
                await asyncio.sleep(0.1)
        raise RuntimeError("Native service did not start")

    async def close(self):
        if self.ws:
            await self.ws.close()
            self.ws = None
        if self.http:
            await self.http.close()
            self.http = None
        await super().close()


def opencode_config(ctx: Context) -> dict:
    config = {"permission": {"*": "ask"}, "agent": {"title": {"disable": True}}}
    opts = ctx.options
    if not any(k in opts for k in ("api_base", "api_key_env", "provider")):
        return config
    provider = opts.get("provider", "gateway")
    key = opts.get("api_key_env")
    model = ctx.model or opts.get("model")
    if not isinstance(provider, str) or not re.fullmatch(
        r"[a-z][a-z0-9_-]{0,39}", provider
    ):
        raise ValueError("Invalid OpenCode provider")
    if (
        not isinstance(key, str)
        or not re.fullmatch(r"[A-Z][A-Z0-9_]*_(API_KEY|AUTH_TOKEN|ACCESS_TOKEN)", key)
        or not ctx.env.get(key)
    ):
        raise ValueError("OpenCode provider key unavailable")
    url = urlsplit(str(opts.get("api_base") or ""))
    if (
        not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or (
            url.scheme != "https"
            and not (
                url.scheme == "http"
                and url.hostname in ("localhost", "127.0.0.1", "::1")
            )
        )
    ):
        raise ValueError("Invalid OpenCode API base")
    if not isinstance(model, str):
        raise ValueError("OpenCode model required")
    model = model.removeprefix(provider + "/")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,249}", model):
        raise ValueError("Invalid OpenCode model")
    config["provider"] = {
        provider: {
            "npm": "@ai-sdk/openai-compatible",
            "name": "Gateway provider",
            "options": {"baseURL": url.geturl(), "apiKey": "{env:" + key + "}"},
            "models": {model: {"name": model}},
        }
    }
    return config


class OpenCode(HttpNative):
    capabilities = frozenset({"resume", "approve"})
    namespace = "OPENCODE"
    username = "opencode"

    async def start(self):
        if self.http:
            return
        port, password = free_port(), secrets.token_urlsafe(32)
        env = dict(self.ctx.env)
        settings = {
            "SERVER_USERNAME": self.username,
            "SERVER_PASSWORD": password,
            "CONFIG_CONTENT": json.dumps(opencode_config(self.ctx)),
            "DISABLE_AUTOUPDATE": "1",
            "DISABLE_MODELS_FETCH": "1",
        }
        env.update({f"{self.namespace}_{k}": v for k, v in settings.items()})
        env.update(
            XDG_DATA_HOME=str(self.ctx.state / "data"),
            XDG_STATE_HOME=str(self.ctx.state / "state"),
            XDG_CACHE_HOME=str(self.ctx.state / "cache"),
        )
        await self.spawn(
            [
                self.ctx.command,
                "serve",
                "--hostname",
                "127.0.0.1",
                "--port",
                str(port),
                "--pure",
            ],
            env,
        )
        self.base = f"http://127.0.0.1:{port}"
        self.http = aiohttp.ClientSession(
            headers={
                "Authorization": aiohttp.encode_basic_auth(self.username, password)
            },
            timeout=aiohttp.ClientTimeout(total=30),
        )
        await self.ready("/global/health")

    async def run(self, prompt, emit, approve):
        if self.active:
            raise RuntimeError("OpenCode turn already active")
        self.active = True
        try:
            await self.start()
            if self.sid:
                info = await self.request("GET", "/session/" + quote(self.sid, safe=""))
                if (
                    not info.get("directory")
                    or Path(info["directory"]).resolve() != self.ctx.cwd.resolve()
                ):
                    raise RuntimeError("OpenCode session directory mismatch")
            else:
                info = await self.request("POST", "/session", json={})
                self.sid = info["id"]
            await emit({"type": "session", "id": self.sid})
            sid = quote(self.sid, safe="")
            # Subscribe before submitting to avoid losing fast events.
            async with self.http.get(
                self.base + "/event", timeout=aiohttp.ClientTimeout(total=None)
            ) as stream:
                if stream.status != 200:
                    raise RuntimeError("OpenCode event stream unavailable")
                body = {"parts": [{"type": "text", "text": prompt}]}
                model_key = self.ctx.model or self.ctx.options.get("model", "")
                if model_key:
                    if "/" not in model_key and self.ctx.options.get(
                        "provider", "gateway"
                    ):
                        model_key = (
                            self.ctx.options.get("provider", "gateway")
                            + "/"
                            + model_key
                        )
                    provider, sep, model = model_key.partition("/")
                    if not sep:
                        raise RuntimeError("OpenCode model must include provider")
                    body["model"] = {"providerID": provider, "modelID": model}
                level = self.ctx.options.get("_effort")
                if level in TRANSPORT_LEVELS[self.ctx.agent]:
                    body["variant"] = level
                await self.request("POST", f"/session/{sid}/prompt_async", json=body)
                roles, parts, text_seen = {}, {}, {}
                started, ended = set(), set()
                async for raw in stream.content:
                    if not raw.startswith(b"data:"):
                        continue
                    data = raw[5:].strip()
                    if not data:
                        continue
                    event = json.loads(data)
                    props = event.get("properties", {})
                    part = props.get("part") or {}
                    info = props.get("info") or {}
                    event_sid = (
                        props.get("sessionID")
                        or part.get("sessionID")
                        or info.get("sessionID")
                    )
                    if event_sid != self.sid:
                        continue
                    kind = event.get("type")
                    if kind == "message.updated":
                        roles[str(info.get("id"))] = info.get("role")
                    elif kind == "message.part.delta" and props.get("field") == "text":
                        pid = str(props.get("partID"))
                        message = str(props.get("messageID"))
                        if (
                            roles.get(message) == "assistant"
                            and parts.get(pid) == "text"
                        ):
                            delta = str(props.get("delta") or "")
                            text_seen[pid] = text_seen.get(pid, "") + delta
                            if delta:
                                await emit({"type": "text", "delta": delta})
                    elif kind == "message.part.updated":
                        pid = str(part.get("id"))
                        message = str(part.get("messageID"))
                        parts[pid] = part.get("type")
                        if roles.get(message) != "assistant":
                            continue
                        if part.get("type") == "text":
                            text = str(part.get("text") or "")
                            previous = text_seen.get(pid, "")
                            if text.startswith(previous) and len(text) > len(previous):
                                await emit(
                                    {"type": "text", "delta": text[len(previous) :]}
                                )
                                text_seen[pid] = text
                        elif part.get("type") == "tool":
                            state = part.get("state") or {}
                            ident = str(part.get("callID") or part.get("id"))
                            status = state.get("status")
                            if (
                                status in ("running", "completed", "error")
                                and ident not in started
                            ):
                                started.add(ident)
                                args = state.get("input")
                                await emit(
                                    {
                                        "type": "tool_start",
                                        "id": ident,
                                        "name": str(part.get("tool") or "tool"),
                                        "parameters": args,
                                        "command": args.get("command", "")
                                        if isinstance(args, dict)
                                        else "",
                                    }
                                )
                            if (
                                status in ("completed", "error") and ident not in ended
                            ):
                                ended.add(ident)
                                await emit(
                                    {
                                        "type": "tool_end",
                                        "id": ident,
                                        "ok": status == "completed",
                                        "parameters": state.get("input"),
                                        "exitCode": exit_code(state, state.get("metadata")),
                                        "output": str(
                                            state.get("output")
                                            or state.get("error")
                                            or ""
                                        ),
                                    }
                                )
                    elif kind == "permission.asked":
                        allowed = await approve(
                            {
                                "command": str(props.get("patterns") or ""),
                                "reason": str(props.get("permission") or "Permission"),
                            }
                        )
                        await self.request(
                            "POST",
                            "/permission/"
                            + quote(str(props["id"]), safe="")
                            + "/reply",
                            json={"reply": "once" if allowed is True else "reject"},
                        )
                    elif kind == "session.error":
                        raise RuntimeError("OpenCode turn failed")
                    elif kind == "session.idle":
                        return
                raise RuntimeError("OpenCode event stream ended")
        finally:
            self.active = False

    async def cancel(self):
        if self.sid and self.http:
            with contextlib.suppress(Exception):
                await self.request(
                    "POST", "/session/" + quote(self.sid, safe="") + "/abort", json={}
                )


class Kilo(OpenCode):
    """Kilo exposes the same session and SSE API under its own configuration."""

    namespace = "KILO"
    username = "kilo"


class Kimi(HttpNative):
    capabilities = frozenset({"resume", "steer", "approve"})

    async def start(self):
        if self.http:
            return
        port = free_port()
        home = self.ctx.state / "kimi"
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = dict(self.ctx.env)
        env["KIMI_CODE_HOME"] = str(home)
        await self.spawn(
            [
                self.ctx.command,
                "web",
                "--no-open",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "silent",
            ],
            env,
        )
        self.base = f"http://127.0.0.1:{port}/api/v1"
        tokenfile = home / "server.token"
        for _ in range(150):
            if tokenfile.is_file():
                break
            if not self.proc or self.proc.returncode is not None:
                break
            await asyncio.sleep(0.1)
        if not tokenfile.is_file():
            raise RuntimeError("Kimi service token unavailable")
        token = tokenfile.read_text().strip()
        self.http = aiohttp.ClientSession(
            headers={"Authorization": "Bearer " + token},
            timeout=aiohttp.ClientTimeout(total=30),
        )
        await self.ready("/meta")

    async def submit(self, prompt: str, ident: str):
        body = {
            "content": [{"type": "text", "text": prompt}],
            "prompt_id": ident,
            "permission_mode": "manual",
        }
        if self.ctx.model:
            body["model"] = self.ctx.model
        await self.request(
            "POST", "/sessions/" + quote(self.sid, safe="") + "/prompts", json=body
        )

    async def run(self, prompt, emit, approve):
        if self.active:
            raise RuntimeError("Kimi turn already active")
        self.active = True
        self.prompt_id = uuid.uuid4().hex
        try:
            await self.start()
            if self.sid:
                info = await self.request(
                    "GET", "/sessions/" + quote(self.sid, safe="")
                )
                data = info.get("data", info)
                cwd = (data.get("metadata") or {}).get("cwd") or data.get("cwd")
                if not cwd or Path(cwd).resolve() != self.ctx.cwd.resolve():
                    raise RuntimeError("Kimi session directory mismatch")
            else:
                info = await self.request(
                    "POST", "/sessions", json={"metadata": {"cwd": str(self.ctx.cwd)}}
                )
                self.sid = info.get("data", info)["id"]
            await emit({"type": "session", "id": self.sid})
            self.ws = await self.http.ws_connect(self.base + "/ws", heartbeat=20)

            async def control(kind, payload):
                ident = uuid.uuid4().hex
                await self.ws.send_json({"type": kind, "id": ident, "payload": payload})
                async with asyncio.timeout(10):
                    while True:
                        msg = await self.ws.receive_json()
                        if msg.get("type") == "ping":
                            await self.ws.send_json(
                                {"type": "pong", "payload": msg.get("payload", {})}
                            )
                        elif msg.get("type") == "ack" and msg.get("id") == ident:
                            if msg.get("code", 0) != 0:
                                raise RuntimeError("Kimi subscription rejected")
                            return

            await control("client_hello", {"client_id": uuid.uuid4().hex})
            await control("subscribe", {"session_ids": [self.sid]})
            await self.submit(prompt, self.prompt_id)
            async for frame in self.ws:
                if frame.type != aiohttp.WSMsgType.TEXT:
                    continue
                msg = json.loads(frame.data)
                if msg.get("type") == "ping":
                    await self.ws.send_json(
                        {"type": "pong", "payload": msg.get("payload", {})}
                    )
                    continue
                if msg.get("session_id") not in (None, self.sid):
                    continue
                payload = msg.get("payload") or {}
                kind = msg.get("type")
                if kind == "assistant.delta":
                    await emit(
                        {"type": "text", "delta": str(payload.get("delta") or "")}
                    )
                elif kind == "thinking.delta":
                    await emit(
                        {"type": "progress", "text": str(payload.get("delta") or "")}
                    )
                elif kind == "tool.call.started":
                    await emit(
                        {
                            "type": "tool_start",
                            "id": str(payload.get("toolCallId") or ""),
                            "name": str(payload.get("name") or "tool"),
                            "parameters": payload.get("args"),
                            "command": payload.get("args") if isinstance(payload.get("args"), str) else "",
                        }
                    )
                elif kind in ("tool.progress", "shell.output"):
                    await emit(
                        {
                            "type": "tool_delta",
                            "id": str(payload.get("toolCallId") or ""),
                            "delta": str(payload.get("output") or ""),
                        }
                    )
                elif kind == "tool.result":
                    await emit(
                        {
                            "type": "tool_end",
                            "id": str(payload.get("toolCallId") or ""),
                            "ok": not payload.get("isError", False),
                            "exitCode": exit_code(payload),
                            "output": str(payload.get("output") or ""),
                        }
                    )
                elif kind == "interaction" and payload.get("status") == "pending":
                    ident = payload.get("interaction_id")
                    if payload.get("kind") == "approval":
                        req = payload.get("request") or {}
                        allowed = await approve(
                            {
                                "command": str(
                                    req.get("tool_input_display")
                                    or req.get("action")
                                    or ""
                                ),
                                "reason": str(req.get("tool_name") or "Kimi approval"),
                            }
                        )
                        response = {
                            "kind": "approval",
                            "decision": "approved" if allowed is True else "rejected",
                        }
                    else:
                        response = {"kind": "question", "dismissed": True}
                    await self.request(
                        "POST",
                        "/sessions/"
                        + quote(self.sid, safe="")
                        + "/interactions/"
                        + quote(str(ident), safe=""),
                        json=response,
                    )
                elif kind in ("prompt.completed", "prompt.aborted"):
                    if (
                        payload.get("promptId", payload.get("prompt_id"))
                        == self.prompt_id
                    ):
                        if kind == "prompt.aborted" or payload.get("reason") in (
                            "failed",
                            "blocked",
                        ):
                            raise RuntimeError("Kimi turn did not complete")
                        return
                elif kind == "resync_required":
                    raise RuntimeError("Kimi event stream requires resynchronization")
            raise RuntimeError("Kimi event stream ended")
        finally:
            self.active = False
            if self.ws:
                await self.ws.close()
                self.ws = None

    async def steer(self, prompt):
        if not self.active or not self.sid:
            raise RuntimeError("No active Kimi turn")
        ident = uuid.uuid4().hex
        await self.submit(prompt, ident)
        await self.request(
            "POST",
            "/sessions/" + quote(self.sid, safe="") + "/prompts::steer",
            json={"prompt_ids": [ident]},
        )

    async def cancel(self):
        if self.active and self.sid and self.http:
            with contextlib.suppress(Exception):
                await self.request(
                    "POST",
                    "/sessions/"
                    + quote(self.sid, safe="")
                    + "/prompts/"
                    + self.prompt_id
                    + ":abort",
                    json={},
                )
