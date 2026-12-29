"""Private JSON lines worker for Freehand. All bash calls require approval."""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import os
import re
import select
import stat
import sys
import threading
import time
import types
import urllib.error
import urllib.request
import uuid
import uuid
from pathlib import Path
from urllib.request import BaseHandler

_wire = sys.stdout
_write_lock = threading.Lock()
_pending: dict[str, tuple[threading.Event, list[bool]]] = {}
_pending_lock = threading.Lock()


def send(data: dict) -> None:
    with _write_lock:
        _wire.write(json.dumps(data, ensure_ascii=False) + "\n")
        _wire.flush()


def repository_hint(cwd: Path, boundary: Path) -> Path | None:
    """Optional prompt metadata. Never run Git or follow worktree pointers."""
    if not cwd.is_absolute() or ".." in cwd.parts or not cwd.is_relative_to(boundary):
        return None
    parts = cwd.relative_to(boundary).parts
    if len(parts) >= 32:
        return None
    # The worker is already sandboxed. Walk from the authorized root with
    # directory handles so a concurrent symlink swap cannot redirect a probe.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    here, found = boundary, None
    try:
        if boundary.resolve(strict=True) != boundary:
            return None
        directory = os.open(boundary, flags)
        try:
            for part in (None, *parts):
                if part is not None:
                    child = os.open(part, flags, dir_fd=directory)
                    os.close(directory)
                    directory = child
                    here = here / part
                try:
                    marker = os.stat(".git", dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                # A worktree's .git can be a file pointing outside the project.
                # Only inspect the marker's type, never its contents.
                if not (stat.S_ISDIR(marker.st_mode) or stat.S_ISREG(marker.st_mode)):
                    return None
                found = here
        finally:
            os.close(directory)
    except (OSError, RuntimeError):
        return None
    return found


def setup_context(session, cwd: Path, boundary: Path):
    """Scope optional environment hints to this isolated worker's one session."""
    original = session.context_block
    git_root = session.git_root
    cached = None
    done = threading.Event()

    def inspect():
        nonlocal cached
        try:
            cached = repository_hint(cwd, boundary)
        except Exception:
            # This hint must never trip the worker's fatal thread error hook.
            cached = None
        finally:
            done.set()

    # Only metadata, in the same sandbox as the worker. A slow mount cannot
    # hold up the first call indefinitely. Never cache across workspaces.
    try:
        threading.Thread(target=inspect, daemon=True, name="agw-workspace").start()
    except RuntimeError:
        done.set()

    def context(path, *args, **kwargs):
        send({"type": "timing", "stage": "context/starting"})
        # Preserve all SDK trust decisions. The shortcut is for the optional
        # environment text of project=False sessions only.
        if path == cwd and kwargs.get("project") is False:
            ready = done.wait(0.15)
            if not ready:
                send({"type": "timing", "stage": "context/hintTimeout"})
            session.git_root = lambda current: (
                cached if ready and current == cwd else None
            )
        try:
            return original(path, *args, **kwargs)
        finally:
            session.git_root = git_root
            send({"type": "timing", "stage": "context/ready"})

    session.context_block = context


class BoundChatAuth(BaseHandler):
    """Keep the Keychain key out of session files and tool environments."""

    # Normalize the body before urllib computes Content-Length.
    handler_order = 450

    def __init__(self, route, model, key, notify=None):
        self.route = route
        self.model = model
        self.key = key
        self.notify = notify

    def https_request(self, request):
        if request.full_url != self.route or request.get_method() != "POST":
            raise ValueError("Unexpected model destination")
        body = json.loads(request.data)
        if body.get("model") != self.model:
            raise ValueError("Unexpected model destination")
        # Luna requires explicit "none" for tool requests. Freehand infers
        # "high" from the gpt-6 prefix, and omitting effort also fails.
        if self.model == "openai/gpt-6-luna" and self.route.endswith(
            "/chat/completions"
        ):
            body["reasoning_effort"] = "none"
            request.data = json.dumps(body).encode()
        request.add_unredirected_header("Authorization", "Bearer " + self.key)
        if self.notify:
            self.notify({"type": "timing", "stage": "model/request"})
        return request

    def https_response(self, request, response):
        if self.notify:
            stage = (
                "model/headers" if 200 <= response.status < 300 else "model/rejected"
            )
            self.notify({"type": "timing", "stage": stage})
            if request.full_url == self.route and request.get_method() == "POST":
                request_id = getattr(response, "headers", {}).get("X-Request-ID")
                if isinstance(request_id, str):
                    try:
                        parsed = uuid.UUID(request_id)
                    except ValueError:
                        parsed = None
                    if parsed and parsed.version == 4 and str(parsed) == request_id.lower():
                        self.notify({"type": "request_id", "requestId": request_id})
        return response

    def http_request(self, request):
        raise ValueError("Insecure model destination")


class _SocketLease:
    """A revocable tracker target. Late aborts cannot touch a returned socket."""
    def __init__(self, tracker):
        self.tracker = tracker
        self.lock = threading.Lock()
        self.sockets = []
        self.active = True
        tracker.track(self)

    def track(self, sock):
        if sock is None:
            return sock
        with self.lock:
            if not self.active:
                sock.close()
                raise OSError("cancelled")
            self.sockets.append(sock)
        return sock

    def shutdown(self, how):
        with self.lock:
            if not self.active:
                return
            self.active = False
            for sock in self.sockets:
                try:
                    sock.shutdown(how)
                except OSError:
                    sock.close()

    def revoke(self):
        with self.lock:
            was_active = self.active
            self.active = False
            self.sockets.clear()
            return was_active


class _BoundConnectionPool:
    """One idle connection per isolated worker, with an independent request lease."""
    def __init__(self):
        self.lock = threading.Lock()
        self.idle = None
        self.timer = None
        self.context = None

    def take(self, key):
        with self.lock:
            item, self.idle = self.idle, None
            if self.timer:
                self.timer.cancel()
                self.timer = None
        if item is None:
            return None
        old_key, conn = item
        try:
            # A readable idle socket may contain EOF or unexpected data.
            usable = (old_key == key and conn.sock is not None
                      and not select.select([conn.sock], [], [], 0)[0]
                      and not conn.sock.pending())
        except (OSError, ValueError, AttributeError):
            usable = False
        if usable:
            return conn
        conn.close()
        return None

    def put(self, key, conn):
        with self.lock:
            if self.idle:
                self.idle[1].close()
            self.idle = (key, conn)
            token = object()
            self.token = token
            if self.timer:
                self.timer.cancel()
            def expire():
                with self.lock:
                    if self.idle and self.token is token:
                        self.idle = None
                        conn.close()
            self.timer = threading.Timer(15, expire)
            self.timer.daemon = True
            self.timer.start()

    def install(self, opener, lease, identity):
        # Keep Freehand's tracked connection classes and urllib's proxy processing.
        for handler in opener.handlers:
            if not isinstance(handler, urllib.request.HTTPSHandler):
                continue
            # Freehand creates a fresh default HTTPSHandler and SSLContext for
            # each opener. Keep that verified default context within this binding.
            with self.lock:
                if self.context is None:
                    self.context = handler._context
                handler._context = self.context
            def do_open(handler, http_class, req, **kwargs):
                return self.open(http_class, req, kwargs, lease, identity)
            handler.do_open = types.MethodType(do_open, handler)

    def open(self, http_class, req, kwargs, lease, identity):
        proxy_auth = req.get_header("Proxy-authorization")
        proxy_digest = hashlib.sha256(proxy_auth.encode()).digest() if proxy_auth else None
        key = (req.full_url, req.host, req._tunnel_host, identity,
               repr(sorted((k, id(v)) for k, v in kwargs.items())),
               proxy_digest)
        conn = self.take(key)
        if conn is None:
            conn = http_class(req.host, timeout=req.timeout, **kwargs)
        else:
            conn.timeout = req.timeout
        headers = dict(req.headers)
        headers.update(req.unredirected_hdrs)
        headers = {k.title(): v for k, v in headers.items()}
        tunnel_auth = headers.pop("Proxy-Authorization", None)
        if headers.get("Connection", "").lower() == "close":
            allow_reuse = False
        else:
            allow_reuse = True
        try:
            if conn.sock is not None:
                lease.track(conn.sock)
                conn.sock.settimeout(req.timeout)
            if req._tunnel_host and conn.sock is None:
                conn.set_tunnel(req._tunnel_host, headers={"Proxy-Authorization": tunnel_auth} if tunnel_auth else {})
            try:
                conn.request(req.get_method(), req.selector, req.data, headers,
                             encode_chunked=req.has_header("Transfer-encoding"))
            except OSError as exc:
                raise urllib.error.URLError(exc) from exc
            response = conn.getresponse()
        except BaseException:
            lease.revoke()
            conn.close()
            raise
        response.url = req.get_full_url()
        response.msg = response.reason
        close = response.close
        finish_lock = threading.RLock()
        finished = False
        failed = False
        terminal = False
        terminal_data = False
        def observe_line(line):
            nonlocal terminal, terminal_data
            if line in (b"\n", b"\r\n"):
                terminal = terminal_data
                terminal_data = False
            elif line.startswith(b"data:") and len(line) <= 65536:
                data = line[5:].strip()
                if data == b"[DONE]":
                    terminal_data = True
                elif b'"response.completed"' in data or b'"response.incomplete"' in data:
                    try:
                        terminal_data = json.loads(data).get("type") in (
                            "response.completed", "response.incomplete")
                    except (ValueError, AttributeError):
                        terminal_data = False
                else:
                    terminal_data = False
        # An interrupted chunked read can close the underlying file too.
        # Record exceptions from every streaming read entry point.
        for method in ("read", "read1", "readinto", "readline", "readinto1"):
            original_read = getattr(response, method, None)
            if original_read is None:
                continue
            def guarded(*args, _read=original_read, _method=method, **kwargs):
                nonlocal failed
                try:
                    value = _read(*args, **kwargs)
                    if _method == "readline":
                        observe_line(value)
                    return value
                except BaseException:
                    failed = True
                    raise
            setattr(response, method, guarded)
        def finish():
            nonlocal finished, failed
            with finish_lock:
                if finished:
                    return
                finished = True
                if (terminal and not failed and sys.exc_info()[0] is None
                        and response.chunked and response.chunk_left == 0
                        and response.fp is not None and conn.sock is not None and lease.active):
                    # Only accept the exact final chunk framing. Read raw bytes
                    # with a total deadline so trailers or extra data cannot
                    # turn closing a completed stream into another blocking read.
                    sock = conn.sock
                    timeout = sock.gettimeout()
                    deadline = time.monotonic() + 0.005
                    ending = bytearray()
                    try:
                        while len(ending) < 7 and lease.active:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            sock.settimeout(remaining)
                            byte = response.fp.read1(1)
                            if not byte:
                                break
                            ending.extend(byte)
                            if not b"\r\n0\r\n\r\n".startswith(ending):
                                break
                        if ending == b"\r\n0\r\n\r\n" and lease.active:
                            response.chunk_left = None
                            response._close_conn()
                    except (OSError, ValueError):
                        failed = True
                    finally:
                        try:
                            sock.settimeout(timeout)
                        except OSError:
                            failed = True
                complete = (not failed and response.isclosed() and
                            (response.length == 0 or response.chunked))
                active = lease.revoke()
                close()
                if complete and active and allow_reuse and not response.will_close and conn.sock is not None and response.status < 300:
                    self.put(key, conn)
                else:
                    conn.close()
        response.close = finish
        return response


def bind_chat_key(overrides, key, notify=None):
    from freehand.runtime import providers

    # Freehand constructs a fresh urllib opener for each streaming POST.
    # Add a per-request handler without changing the system or global opener.
    original = getattr(providers._abortable_opener, "_bound_original", providers._abortable_opener)
    pool = _BoundConnectionPool()
    # This pool belongs to this binding and is never shared across credentials.
    identity = overrides["model"]
    path = (
        "/responses"
        if overrides["provider"] == "openai-responses"
        else "/chat/completions"
    )

    def opener(tracker):
        if tracker is None:
            result = original(tracker)
        else:
            lease = _SocketLease(tracker)
            result = original(lease)
            pool.install(result, lease, identity)
        result.add_handler(
            BoundChatAuth(overrides["api_base"] + path, overrides["model"], key, notify)
        )
        return result

    opener._bound_original = original
    providers._abortable_opener = opener


def classify_limit(body, retry_after):
    """Only project safe constants out of the public gateway's HTTP 429."""
    try:
        data = json.loads(body)
    except (ValueError, TypeError, RecursionError):
        data = None
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        error = {}
    codes = {v for v in (error.get("type"), error.get("code")) if isinstance(v, str)}
    message = error.get("message")
    seconds = None
    if type(retry_after) in (float, int) and 0 <= retry_after <= 86400:
        seconds = max(1, math.ceil(retry_after))
    # AI Gateway has historically classified all 4xx responses as
    # invalid_request_error. The vault pause is NOT a quota reset time.
    if (
        "credential_rate_limit" in codes
        or message
        == "1Password service account rate limit reached. Retry after the 1Password quota resets."
    ):
        return "credential_rate_limit", seconds or 60, False
    if codes.intersection(
        {
            "insufficient_quota",
            "quota_exceeded",
            "usage_limit_reached",
            "billing_hard_limit_reached",
            "subscription_sharing_usage_limit_exceeded",
        }
    ):
        return "quota", seconds, False
    transient = bool(codes) and codes <= {"rate_limit_error", "rate_limit_exceeded"}
    # Only retry an explicitly transient rejection with a short server delay.
    return "rate_limit", seconds, transient and seconds is not None and seconds <= 5


class RequestLimits:
    """Bound retries to a single rejected HTTP call, never replay a whole turn."""

    def __init__(self, agent):
        self.agent = agent
        self.original = agent._send_request
        self.reset()

    def reset(self):
        self.failure = None
        self.can_retry = True
        self.http_status = None
        self.compaction_failed = False

    def classify(self, event):
        # SDK summaries may contain credentials or arbitrary model text.
        # Only send closed codes and numeric HTTP status over the worker pipe.
        status = event.get("status")
        summary = event.get("summary")
        summary = summary if isinstance(summary, str) else ""
        if status in ("stopped_refusal", "stopped_usage_limit", "stopped_max_cost", "stopped_max_turns"):
            reason = status
        elif event.get("not_sent") or summary.startswith(("SessionBusy(", "The model is working on this session")):
            reason = "session_busy"
        elif (self.compaction_failed and status == "context_full") or summary.startswith(
            "The service rejected the compacted conversation"
        ):
            reason = "compaction_failed"
        elif status == "context_full" or self.http_status == 413:
            reason = "context_full"
        elif summary.startswith("the model returned no assistant text"):
            reason = "empty_reply"
        elif self.http_status in (401, 403):
            reason = "model_auth"
        elif self.http_status and self.http_status < 500:
            reason = "model_rejected"
        elif self.http_status or summary.startswith(("ConnectionError(", "TimeoutError(", "ConnectionRefusedError(")):
            reason = "model_unavailable"
        else:
            reason = "worker_failed"
        return {"reason": reason, "status": self.http_status}

    def request(self, token, kind):
        from freehand.runtime import providers
        from freehand.runtime.agent import ModelError

        self.failure = None
        self.http_status = None
        while True:
            try:
                reply = self.original(token, kind)
                self.can_retry = False
                self.http_status = None
                return reply
            except providers.HTTPStatusError as exc:
                self.http_status = exc.status
                if exc.status != 429:
                    raise
                reason, seconds, transient = classify_limit(exc.body, exc.retry_after)
                self.agent._check_cancel()
                if self.can_retry and transient and not self.agent._response_started:
                    self.can_retry = False
                    send({"type": "timing", "stage": "model/retry"})
                    if self.agent._backoff(
                        seconds, "HTTP 429", 0, status=429, max_retries=1
                    ):
                        continue
                self.failure = {"status": 429, "reason": reason, "retry_after": seconds}
                # Bypass the SDK's second, independent stream retry loop. The
                # provider body must not enter any messages sent to the phone.
                raise ModelError(429, json.dumps({"error": {"code": reason}})) from None


def _mistral_profile(agent):
    cfg = agent.cfg
    return (
        agent.provider.name == cfg.get("provider") == "openai-chat"
        and cfg.get("api_base") == "http://127.0.0.1:18765/v1"
        and cfg.get("model") == "mistral-5-nano"
        and cfg.get("auth") in ("none", "api_key")
        and not cfg.get("gateway")
        and cfg.get("context_window") == 262144
    )


def configure_omni(session, enabled):
    # This runs after isolation, in the per-thread FREEHAND_HOME. No token,
    # remote URL or operator home is included in the worker configuration.
    spec = {
        "command": "/usr/bin/socat",
        "args": ["STDIO", "UNIX-CONNECT:/run/omni.sock"],
    }
    servers = dict(session.load_settings().get("mcp_servers") or {})
    if enabled:
        if "omni" in servers and servers["omni"] != spec:
            raise ValueError("Conflicting Omni registration")
        if "omni" not in servers:
            session.save_setting("mcp_servers", {**servers, "omni": spec})
    elif servers.get("omni") == spec:
        del servers["omni"]
        session.save_setting("mcp_servers", servers)


def bind_local_model(controller, overrides):
    """Resume the same local Chat transcript only on the original endpoint."""
    agent = controller.agent
    if (
        agent.provider.name != "openai-chat"
        or agent.cfg.get("api_base") != overrides["api_base"]
        or agent.cfg.get("auth") != "none"
        or agent.cfg.get("gateway")
    ):
        raise ValueError("Unexpected local Freehand connection")
    model = overrides["model"]
    if agent.cfg.get("model") != model:
        controller.configure("model", model)
        if agent.cfg.get("model") != model:
            raise ValueError("Local model change did not take effect")
    # The SDK loads the original session config on resume, even after a
    # model switch. Override only the live worker, never rewrite user files.
    window = overrides.get("context_window")
    if window:
        output = overrides.get("max_output_tokens") or window // 4
        agent.cfg["context_window"] = window
        agent.cfg["max_output_tokens"] = output
        # Reserve a full answer plus tool output. The SDK estimates one token
        # per four characters before its first measured usage checkpoint.
        # Its default 20k recent tail can prevent any split on a 32k model.
        agent.cfg["compaction"] = overrides.get("compaction") or {
            "enabled": True,
            "reserve_tokens": min(window // 2, max(window // 4, 2 * output)),
            "keep_recent_tokens": min(window // 8, 20000),
        }


def apply_strata_effort(agent, params):
    if not _mistral_profile(agent) or not isinstance(params, dict):
        raise ValueError("Unexpected Strata provider")
    effort = params.get("reasoning_effort")
    budget = params.get("reasoning_budget_tokens")
    if effort not in ("low", "high", "max") or type(budget) is not int or not 0 <= budget < 8192:
        raise ValueError("Invalid Strata reasoning options")
    agent.cfg["reasoning_effort"] = effort
    agent.cfg["request_extra"] = {
        **(agent.cfg.get("request_extra") or {}),
        "reasoning_effort": effort,
        "reasoning_budget_tokens": budget,
    }


def apply_effort(agent, effort, budgets):
    """Reapply on every turn, including warm workers and resumed sessions."""
    if budgets is None:
        if agent.provider.name != "openai-responses":
            raise ValueError("Unexpected session provider")
        agent.cfg["reasoning_effort"] = effort
        return
    if agent.provider.name != "openai-chat" or effort not in budgets:
        raise ValueError("Unsupported local effort")
    # On this API a zero budget alone means unlimited thinking.
    agent.cfg["request_extra"] = {
        **(agent.cfg.get("request_extra") or {}),
        "chat_template_kwargs": {"enable_thinking": effort != "none"},
        "thinking_budget": budgets[effort],
    }


def check_controller(controller):
    """Check the runtime contract before accepting a prompt, including on resume."""
    agent = controller.agent
    inspect.signature(controller.send).bind("test", mode="steer")
    inspect.signature(agent._send_request).bind(None, "test")
    if not (
        hasattr(agent, "pre_bash_hook")
        and hasattr(controller.snaps, "_permanent_disabled")
        and hasattr(controller.snaps, "disabled")
        and callable(controller.interrupt)
        and callable(controller.listeners.append)
        and callable(controller.suggestions.cancel)
        and callable(agent._check_cancel)
        and callable(agent._backoff)
    ):
        raise RuntimeError("Missing Freehand control or approval capability")


def main() -> None:
    from freehand import control, session

    try:
        inspect.signature(session.create).bind(
            Path.cwd(), interactive=True, project=False, overrides={}
        )
        if not callable(session.auto_titles):
            raise TypeError()
    except (AttributeError, TypeError, ValueError):
        send({"type": "error", "message": "Incompatible Freehand session API"})
        return
    controller = None
    # The gateway owns approvals and history. Disable auxiliary model calls and
    # background Git snapshots, which can outlive the approved turn.
    session.auto_titles = lambda: False
    threading.excepthook = lambda args: send(
        {
            "type": "error",
            "message": "Background worker failed: " + args.exc_type.__name__,
        }
    )

    def approve_bash(command: str) -> str | None:
        ident = uuid.uuid4().hex
        event, answer = threading.Event(), []
        with _pending_lock:
            _pending[ident] = (event, answer)
        try:
            send(
                {
                    "type": "approval",
                    "id": ident,
                    "command": command,
                    "reason": "Freehand bash command",
                }
            )
            if event.wait(120) and answer and answer[0]:
                return None
            return "Command denied or approval expired."
        finally:
            with _pending_lock:
                _pending.pop(ident, None)

    try:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
                op = msg.get("op")
                if op == "init" and controller is None:
                    send({"type": "timing", "stage": "worker/initializing"})
                    cwd = Path(msg["cwd"])
                    sid = msg.get("session_id")
                    live_reasoning = msg.get("live_reasoning") is True
                    overrides = msg.get("overrides") or {}
                    budgets = msg.get("thinking_budgets")
                    if "omni_mcp" in msg:
                        configure_omni(session, msg["omni_mcp"])
                    if "chat_key" in msg:
                        bind_chat_key(overrides, msg.pop("chat_key"), send)
                    if sid:
                        if (
                            not isinstance(sid, str)
                            or Path(sid).name != sid
                            or sid in (".", "..")
                        ):
                            raise ValueError()
                        d = session.sessions_dir() / sid
                        if d.is_symlink() or not (d / "session.json").is_file():
                            raise ValueError()
                        if Path(session.info(d)["cwd"]).resolve() != cwd.resolve():
                            raise ValueError()
                    else:
                        d = session.create(
                            cwd, interactive=True, project=False, overrides=overrides
                        )
                    send({"type": "timing", "stage": "worker/sessionLoaded"})
                    candidate = control.Controller(d, cwd)
                    check_controller(candidate)
                    candidate.agent.pre_bash_hook = approve_bash
                    if candidate.agent.pre_bash_hook is not approve_bash:
                        raise RuntimeError("Cannot install command approval")
                    if budgets is not None:
                        bind_local_model(candidate, overrides)
                    controller = candidate
                    limits = RequestLimits(controller.agent)
                    controller.agent._send_request = limits.request
                    if controller.fresh:
                        setup_context(
                            session, cwd, Path(msg.get("workspace_root", str(cwd)))
                        )
                    controller.snaps._permanent_disabled = True
                    controller.snaps.disabled = (
                        "Snapshots disabled for gateway sessions"
                    )

                    last_status = ["error"]

                    def on_event(e: dict) -> None:
                        kind = e.get("type")
                        if kind == "text":
                            send({"type": "text", "delta": str(e.get("delta") or "")})
                        elif kind == "reasoning":
                            delta = e.get("delta")
                            if live_reasoning and isinstance(delta, str) and delta and not e.get("redacted"):
                                send({"type": "summary_delta", "delta": delta})
                            else:
                                send({"type": "progress"})
                        elif kind == "tool_start":
                            args = e.get("args") or {}
                            send(
                                {
                                    "type": "tool_start",
                                    "id": str(e.get("id") or e.get("name") or "bash"),
                                    "name": str(e.get("name") or "bash"),
                                    "parameters": args,
                                    "command": str(args.get("command") or ""),
                                }
                            )
                        elif kind == "tool_output":
                            send(
                                {
                                    "type": "tool_delta",
                                    "id": str(e.get("id") or e.get("name") or "bash"),
                                    "delta": str(e.get("delta") or ""),
                                }
                            )
                        elif kind == "tool_end":
                            send(
                                {
                                    "type": "tool_end",
                                    "id": str(e.get("id") or e.get("name") or "bash"),
                                    "ok": bool(e.get("ok")),
                                    "exitCode": e.get("exitCode", e.get("exit_code")),
                                    "output": str(e.get("output") or ""),
                                }
                            )
                        elif kind == "compaction_start":
                            send({"type": "timing", "stage": "context/compacting"})
                        elif kind == "compaction":
                            limits.compaction_failed = str(e.get("note", "")).startswith("Context compaction skipped")
                            stage = "context/compactionFailed" if limits.compaction_failed else "context/compacted"
                            send({"type": "timing", "stage": stage})
                        elif kind == "turn_end":
                            last_status[0] = e.get("status")
                            if not limits.failure and last_status[0] not in ("replied", "done"):
                                limits.failure = limits.classify(e)
                        elif kind == "idle":
                            ok = last_status[0] in ("replied", "done")
                            send(
                                {
                                    "type": "_done",
                                    "ok": ok,
                                    **(
                                        {"failure": limits.failure}
                                        if not ok and limits.failure
                                        else {}
                                    ),
                                }
                            )
                            last_status[0] = "error"

                    controller.listeners.append(on_event)
                    send({"type": "session", "id": d.name})
                elif op == "approval":
                    with _pending_lock:
                        entry = _pending.get(msg.get("id"))
                        if entry:
                            entry[1].append(msg.get("allowed") is True)
                            entry[0].set()
                elif op == "send" and controller:
                    if not controller.busy:
                        limits.reset()
                    if "strata" in msg:
                        apply_strata_effort(controller.agent, msg["strata"])
                    elif "effort" in msg or budgets is not None:
                        apply_effort(controller.agent, msg.get("effort"), budgets)
                    controller.send(
                        str(msg.get("text") or ""), mode=msg.get("mode", "steer")
                    )
                elif op == "cancel" and controller:
                    with _pending_lock:
                        for event, answer in _pending.values():
                            answer.append(False)
                            event.set()
                    controller.interrupt()
                elif op == "close":
                    break
                else:
                    raise ValueError()
            except Exception:
                send({"type": "error", "message": "Freehand request failed"})
                # A queued send must never reach a partly initialized controller.
                return
    finally:
        with _pending_lock:
            for event, answer in _pending.values():
                answer.append(False)
                event.set()
        if controller:
            controller.interrupt()
            controller.closed = True
            controller.suggestions.cancel()


if __name__ == "__main__":
    sys.stdout = sys.stderr
    main()
