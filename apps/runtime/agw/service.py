"""The management socket is user-only. The remote dispatcher cannot reach it."""

import asyncio
import contextlib
import fcntl
import json
import os
import re
import signal
import sys
import time

from .api_paths import MODEL_BASE
from .config import BINARY, DEFAULT_MAX_ACTIVE_GLOBAL, HOME, SOCKET, mkdir
from . import diagnostics
from . import host_ops
from .dispatch import method_name
from .engine import Host
from .health import Health
from .journal import Journal, NotificationTrace, TIMINGS, safe_timings
from .pairing import pairing_qr
from .protocol import published_models
from .store import dump, uid
from .runtime import Runtime, profile_available

LIMIT = 8 * 1024 * 1024


class Transport:
    def __init__(self, on_event):
        self.proc = None
        self.reader = None
        self.waiters = {}
        self.on_event = on_event

    async def start(self, env):
        self.proc = await asyncio.create_subprocess_exec(
            str(BINARY),
            cwd=HOME,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=LIMIT,
        )
        self.reader = asyncio.create_task(self.read())

    async def read(self):
        try:
            while line := await self.proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("op") == "reply":
                    ident = msg.get("id")
                    fut = self.waiters.get(ident) if isinstance(ident, str) else None
                    if fut and not fut.done():
                        if "error" in msg:
                            fut.set_exception(RuntimeError(str(msg["error"])[:100]))
                        elif "result" in msg:
                            fut.set_result(msg["result"])
                        else:
                            fut.set_exception(RuntimeError("Invalid transport reply"))
                else:
                    self.on_event(msg)
        finally:
            for fut in list(self.waiters.values()):
                if not fut.done():
                    fut.set_exception(RuntimeError("Transport unavailable"))

    async def call(self, op, host, **kwargs):
        if not self.proc or self.proc.returncode is not None or self.reader.done():
            raise RuntimeError("Transport unavailable")
        i = uid()
        payload = (dump(dict(op=op, host=host, id=i, **kwargs)) + "\n").encode()
        if len(payload) >= LIMIT:
            raise ValueError("Response exceeds transport size limit")
        fut = self.waiters[i] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(30):
                self.proc.stdin.write(payload)
                await self.proc.stdin.drain()
                return await fut
        finally:
            self.waiters.pop(i, None)

    async def close(self):
        if self.proc:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 10)
            except TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        if self.reader:
            await asyncio.gather(self.reader, return_exceptions=True)


class Connection:
    def __init__(self, transport, host, ident, log):
        self.transport = transport
        self.host = host
        self.ident = ident
        self.log = log
        self.probes = diagnostics.ProbeSequence()
        self.notices = NotificationTrace(log, host.profile.key)
        self.resume_lock = asyncio.Lock()
        self.queue = asyncio.Queue(128)
        self.parallel_tasks = set()
        self.parallel_semaphores = {
            "long": asyncio.Semaphore(4),
            "control": asyncio.Semaphore(8),
        }
        self.task = asyncio.create_task(self.run())
        self.ready = False
        self.closed = False

    async def send_resume(self, response, notice):
        # A live delta must not overtake the prefix on this connection.
        async with self.resume_lock:
            await self._send(response)
            await self._send(notice)

    async def __call__(self, response):
        if self.resume_lock.locked():
            async with self.resume_lock:
                return await self._send(response)
        return await self._send(response)

    async def _send(self, response):
        if self.closed:
            raise ConnectionError("Closed")
        outcome = "sendFailed"
        started = time.monotonic()
        try:
            await self.transport.call(
                "send", self.host.profile.key, connection=self.ident, message=response
            )
            outcome = "sent"
        finally:
            row = diagnostics.CURRENT.get()
            if row is not None and "method" not in response:
                row.update(
                    delivery=outcome, replyMs=int((time.monotonic() - started) * 1000)
                )
            self.notices.record(response, outcome)

    def disconnect(self):
        self.closed = True
        self.host.disconnect(self)
        for task in tuple(self.parallel_tasks):
            task.cancel()
        self.task.cancel()

    def _parallel_kind(self, msg):
        method = msg.get("method")
        if not isinstance(method, str):
            return None
        params = msg.get("params") or {}
        kind = host_ops.parallel_class(method, params)
        if kind:
            return kind
        if method in {"thread/search", "thread/search/stream"}:
            return "long"
        if method in {"thread/search/cancel", "thread/search/stream/cancel"}:
            return "control"
        return None

    async def run(self):
        try:
            while True:
                queued, msg = await self.queue.get()
                queue_ms = int((time.monotonic() - queued) * 1000)
                kind = self._parallel_kind(msg)
                if kind:
                    if len(self.parallel_tasks) >= 24:
                        await asyncio.wait(
                            tuple(self.parallel_tasks),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                    task = asyncio.create_task(self._run_parallel(msg, queue_ms, kind))
                    self.parallel_tasks.add(task)
                    task.add_done_callback(self._parallel_done)
                    continue
                await self.process(msg, queue_ms)
        except (OSError, RuntimeError, ValueError, TimeoutError):
            pass
        finally:
            self.closed = True
            self.host.disconnect(self)
            for task in tuple(self.parallel_tasks):
                task.cancel()
            if self.parallel_tasks:
                await asyncio.gather(
                    *tuple(self.parallel_tasks), return_exceptions=True
                )

    async def _run_parallel(self, msg, queue_ms, kind):
        async with self.parallel_semaphores[kind]:
            await self.process(msg, queue_ms)

    def _parallel_done(self, task):
        self.parallel_tasks.discard(task)
        if not task.cancelled():
            with contextlib.suppress(Exception):
                task.exception()

    async def process(self, msg, queue_ms=0):
        method = msg.get("method")
        if "method" not in msg:
            if self.ready:
                self.host.approval_response(self, msg)
            return
        trace = self.log(self.host.profile.key, method_name(method))
        token = diagnostics.begin(trace, queue_ms)
        started = time.monotonic()
        try:
            if not self.ready and method != "initialize":
                trace["reason"] = "Initialize first"
                if type(msg.get("id")) in (int, str):
                    await self(
                        {
                            "id": msg["id"],
                            "error": {
                                "code": -32002,
                                "message": "Initialize first",
                            },
                        }
                    )
                code = -32002
            else:
                self.probes.observe(trace, method, msg.get("params") or {}, started)
                code = await self.host.handle(self, msg, trace=trace)
                if method == "initialize" and code == 0:
                    self.ready = True
            if code is None:
                trace["outcome"] = "notification"
            else:
                trace.update(code=code, outcome="ok" if code == 0 else "error")
        finally:
            trace.setdefault("outcome", "disconnected")
            trace["durationMs"] = int((time.monotonic() - started) * 1000)
            diagnostics.CURRENT.reset(token)


class Service:
    def __init__(self, cfg):
        self.cfg = cfg
        self.hosts = {}
        self._draining = set()
        self.connections = {}
        self.transport = Transport(self.event)
        self.errors = {}
        self.stop = asyncio.Event()
        self.lock = asyncio.Lock()
        self.journal = Journal(HOME, cfg.profiles)
        self.proc_events = self.journal.rows
        self.health = Health(HOME)
        self.runtime = Runtime(self, HOME)

    def log(self, key, what):
        return self.journal.log(key, what)

    def flush_events(self):
        self.journal.flush()

    def timing(self, agent, event, elapsed):
        if isinstance(event, str) and event in TIMINGS:
            self.log(agent, event)["durationMs"] = elapsed

    def turn_finished(
        self,
        agent,
        status,
        duration_ms,
        *,
        reason=None,
        timings=None,
        model_failure=None,
    ):
        row = self.log(agent, "worker/completed")
        row.update(outcome=status, durationMs=duration_ms)
        if times := safe_timings(timings):
            row["timingsMs"] = times
        if reason:
            row["reason"] = reason
        if model_failure:
            row["httpStatus"] = model_failure.status
            if model_failure.retry_after:
                row["retryAfterSec"] = model_failure.retry_after

    def runtime_request_id(self, agent, thread_id, turn_id, request_id):
        connection = self.runtime.connections.get((agent, thread_id))
        if connection and connection.turn_id == turn_id:
            connection.request_id(request_id)

    def connection_done(self, pair, client):
        # An earlier writer can finish after a new connection reused its ID.
        if self.connections.get(pair) is client:
            self.connections.pop(pair)
            self.log(pair[0], "disconnected")

    def event(self, msg):
        if not isinstance(msg, dict):
            return
        key, ident, op = msg.get("host"), msg.get("connection"), msg.get("op")
        if (
            not isinstance(key, str)
            or key not in self.hosts
            or not isinstance(ident, str)
        ):
            return
        pair = (key, ident)
        if op in ("open", "close"):
            old = self.connections.pop(pair, None)
            if old:
                old.disconnect()
            if op == "open":
                client = Connection(self.transport, self.hosts[key], ident, self.log)
                self.connections[pair] = client
                client.task.add_done_callback(
                    lambda _: self.connection_done(pair, client)
                )
            self.log(key, op)
        if op == "message" and pair in self.connections:
            if not isinstance(msg.get("message"), dict):
                self.log(key, "invalid message")
                return
            client = self.connections[pair]
            try:
                client.queue.put_nowait((time.monotonic(), msg["message"]))
            except asyncio.QueueFull:
                client.disconnect()
                self.connections.pop(pair, None)
                self.log(key, "client overloaded")

    async def enable(self, key):
        if key in self.hosts:
            return
        cloud_host = self.runtime.cloud_only_hosts.get(key)
        if cloud_host:
            if cloud_host.active:
                raise RuntimeError("Wait for cloud-only turns to finish")
            await self.runtime.close_cloud_only_hosts({key})
            binding = self.runtime.binding.load()
            if binding and key in binding.get("cloudOnlyAgents", []):
                binding["cloudOnlyAgents"] = [
                    agent_id
                    for agent_id in binding["cloudOnlyAgents"]
                    if agent_id != key
                ]
                self.runtime.binding.save(binding)
                self.runtime.wake()
        p = self.cfg.profiles[key]
        if p.kind != "echo" and not p.command:
            raise RuntimeError("CLI unavailable")
        props = dict(name=p.label, dir=str(mkdir(HOME / "hosts")))
        status = await self.transport.call("start", key, **props)
        account = status["accountKey"]
        if not re.fullmatch("[a-f0-9]{20}", account):
            raise RuntimeError("Invalid account scope")
        try:
            self.hosts[key] = Host(
                self.cfg, p, account, status, active_count=self.admission_count
            )
            self.hosts[key].on_turn_finished = self.turn_finished
            self.hosts[key].on_timing = self.timing
            self.hosts[key].on_request_id = self.runtime_request_id
            self.hosts[key].discovery.start()
        except BaseException:
            await self.transport.call("stop", key)
            raise
        self.errors.pop(key, None)
        self.log(key, "enabled")

    async def disable(self, key):
        h = self.hosts.pop(key, None)
        if h:
            for pair in list(self.connections):
                if pair[0] == key:
                    self.connections.pop(pair).disconnect()
            # Keep draining turns in the global count until their workers stop.
            self._draining.add(h)
            try:
                await h.close()
            finally:
                self._draining.discard(h)
            with contextlib.suppress(Exception):
                await self.transport.call("stop", key)
            self.log(key, "stopped")

    async def reconcile(self):
        async with self.lock:
            for key in sorted(self.cfg.enabled):
                h = self.hosts.get(key)
                try:
                    if not h:
                        await self.enable(key)
                    else:
                        current = await self.transport.call("status", key)
                        if current.get("accountKey") != h.account:
                            raise RuntimeError("Account changed")
                        if current["status"] != h.status["status"]:
                            self.log(key, current["status"])
                        h.status = current
                        await h.reap()
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    TimeoutError,
                ) as exc:
                    self.errors[key] = type(exc).__name__
                    if h:
                        await self.disable(key)

    def admission_count(self):
        if time.monotonic() < getattr(self, "_maintenance_until", 0):
            raise RuntimeError("Gateway is preparing to stop")
        return self.active_count()

    def active_count(self):
        # Admission and insertion in host.active do not yield to the event loop.
        cloud_only = tuple(
            getattr(getattr(self, "runtime", None), "cloud_only_hosts", {}).values()
        )
        return sum(
            len(h.active)
            for h in (*self.hosts.values(), *self._draining, *cloud_only)
        )

    def status(self):
        agents = []
        for key, profile in self.cfg.profiles.items():
            row = dict(
                id=key,
                name=profile.label,
                backend=profile.kind,
                available=bool(profile.command or profile.kind == "echo"),
                environmentModes=sys.platform == "darwin",
                enabled=key in self.cfg.enabled,
                status=self.hosts[key].status["status"]
                if key in self.hosts
                else "error"
                if key in self.errors
                else "disabled",
                active=len(self.hosts[key].active) if key in self.hosts else 0,
                clients=sum(1 for host_key, _ in self.connections if host_key == key),
            )
            if profile.kind == "freehand":
                row["modelBindingRequired"] = False
            gateway_target = (
                profile.kind == "freehand"
                and profile.options.get("api_base") == MODEL_BASE
                and profile.options.get("provider") in ("openai-chat", "openai-responses")
                and bool(profile.options.get("model") or next((m for m in profile.models if m), ""))
                and "api_key_env" not in profile.options
            )
            legacy_invalid = profile.kind == "freehand" and "arca_profile_id" in profile.options and not gateway_target
            if gateway_target or legacy_invalid:
                from .gateway_model import binding_status

                required_model = profile.options.get("model") or next(
                    (model for model in profile.models if model), ""
                )
                protocol = profile.options.get("provider")
                required_protocol = {
                    "openai-responses": "openai-responses",
                    "openai-chat": "openai-completions",
                }.get(protocol, "")
                row["modelBindingRequired"] = True
                row["bindingTargetValid"] = gateway_target
                row.update(binding_status(key, required_model, required_protocol))
            agents.append(row)
        return {
            "concurrency": {
                "active": self.active_count(),
                "maxActivePerHost": self.cfg.limit,
                "maxActiveGlobal": getattr(
                    self.cfg, "global_limit", DEFAULT_MAX_ACTIVE_GLOBAL
                ),
            },
            "diagnostics": {
                "archiveAvailable": not self.journal.degraded,
                "pending": len(self.journal.pending),
                "dropped": self.journal.dropped,
            },
            "pid": os.getpid(),
            "transport": bool(
                self.transport.reader and not self.transport.reader.done()
            ),
            "agents": agents,
        }

    async def control(self, command):
        op = command["op"]
        key = command.get("host")
        if op in {"approvals", "resolve-approval"}:
            rows = []
            for agent, host in (self.runtime.cloud_only_hosts | self.hosts).items():
                for rid, (owner, row) in getattr(host, "approval_details", {}).items():
                    pending = host.approvals.get(rid)
                    turn = host.active.get(row["threadId"])
                    if (not pending or pending[0] is not owner or pending[1].done()
                            or not turn or turn.turn["id"] != row["turnId"]
                            or time.time() >= row["expiresAt"]):
                        continue
                    if op == "approvals":
                        rows.append(dict(row, host=agent))
                    elif (agent == key and command.get("decision") in ("accept", "decline")
                          and all(command.get(k) == row[k] for k in ("approvalId", "threadId", "turnId"))):
                        accepted = command["decision"] == "accept"
                        if rid in getattr(self.runtime, "approvals", {}):
                            self.runtime.approval_resolved(
                                owner, rid, "accepted" if accepted else "declined"
                            )
                        pending[1].set_result(accepted)
                        return {"resolved": True}
            if op == "resolve-approval":
                raise ValueError("Approval expired or mismatched")
            return rows
        if op == "prepare-stop":
            if self.active_count():
                raise RuntimeError("Wait for active turns to finish")
            self._maintenance_until = time.monotonic() + 30
            return {"ready": True, "pid": os.getpid()}
        if op == "runtime-status":
            return self.runtime.status()
        if op == "runtime-bind":
            value = command.get("binding")
            if not isinstance(value, dict):
                raise ValueError("Invalid runtime binding")
            agents = value.get("allowedAgents", [])
            if not isinstance(agents, list) or not all(isinstance(key, str) for key in agents):
                raise ValueError("Invalid runtime agent allowlist")
            cloud_only = value.get("cloudOnlyAgents", [])
            if (
                not isinstance(cloud_only, list)
                or not all(isinstance(key, str) for key in cloud_only)
                or len(set(cloud_only)) != len(cloud_only)
                or not set(cloud_only).issubset(agents)
            ):
                raise ValueError("Invalid cloud-only agent allowlist")
            for key in agents:
                profile = self.cfg.profiles.get(key)
                if profile is None:
                    raise ValueError("Unknown runtime agent")
                if key in cloud_only:
                    if (
                        key in self.cfg.enabled
                        or profile.kind == "echo"
                        or not profile_available(profile)
                    ):
                        raise ValueError("Cloud-only agent is not locally available")
                elif key not in self.cfg.enabled:
                    raise ValueError("Runtime agent must be locally enabled")
            return await self.runtime.configure("bind", value)
        if op in {"runtime-connect", "runtime-disconnect", "runtime-unbind"}:
            action = op.removeprefix("runtime-")
            return await self.runtime.configure(action)
        if op == "status":
            return self.status()
        if op == "logs":
            return await self.journal.query(
                agent=key,
                **{
                    k: command[k]
                    for k in (
                        "limit",
                        "trace",
                        "flow",
                        "selectionRef",
                        "since",
                        "before",
                    )
                    if k in command
                },
            )
        if op == "activity":
            rows = []
            for agent, host in (self.runtime.cloud_only_hosts | self.hosts).items():
                for meta in host.store.recent_activity():
                    tokens = (meta.get("_tokenUsage") or {}).get("total", {}).get("totalTokens")
                    last = host.store.db.execute(
                        "SELECT json_extract(body,'$.status'), json_extract(body,'$.durationMs') "
                        "FROM turns WHERE thread=? ORDER BY rowid DESC LIMIT 1", (meta["id"],)
                    ).fetchone()
                    rows.append(dict(agent=agent, id=meta["id"], model=meta.get("model"),
                                     updatedAt=meta["updatedAt"], tokens=tokens,
                                     status=last[0] if last else None, durationMs=last[1] if last else None))
            return sorted(rows, key=lambda r: r["updatedAt"], reverse=True)[:100]
        if op == "sessions":
            return [
                dict(
                    id=row["id"],
                    agent=k,
                    updatedAt=row["updatedAt"],
                    active=row["id"] in h.active,
                )
                for k, h in (getattr(self.runtime, "cloud_only_hosts", {}) | self.hosts).items()
                if not key or k == key
                for row in h.store.list()
            ]
        if key not in self.cfg.profiles:
            raise ValueError("Unknown agent")
        if op in {"enable", "disable"}:
            async with self.lock:
                if op == "enable":
                    await self.enable(key)
                    self.cfg.enabled.add(key)
                else:
                    self.cfg.enabled.discard(key)
                    self.errors.pop(key, None)
                    await self.disable(key)
                self.cfg.save_enabled()
            return {"id": key, "enabled": key in self.cfg.enabled}
        if key not in self.hosts:
            raise ValueError("Host inactive")
        if op == "models":
            host = self.hosts[key]
            await host.discovery.ready(force=command.get("refresh") is True)
            profile = host.profile
            return dict(
                source=host.discovery.source,
                refreshStatus=host.discovery.outcome,
                refreshDurationMs=host.discovery.elapsed_ms,
                model=profile.default,
                effort=host.default_effort,
                data=published_models(profile, host.default_effort),
            )
        if op == "sync-version":
            async with self.lock:
                host = self.hosts.get(key)
                if not host or host.status["status"] != "connected":
                    raise RuntimeError("Host not connected")
                if self.active_count():
                    raise RuntimeError("Wait for active turns to finish")
                return await self.transport.call(op, key)
        if op == "pairView":
            pair = await self.transport.call("pair", key)
            qr = pairing_qr(pair)
            return {"qr": qr.get_matrix(), "expiresAt": pair["expiresAt"]}
        if op in {"pair", "clients", "revoke"}:
            fields = {}
            if op == "clients":
                fields["detail"] = bool(command.get("detail"))
            if op == "revoke":
                fields["clientId"] = command["clientId"]
            return await self.transport.call(op, key, **fields)
        raise ValueError("Unknown action")

    async def local(self, reader, writer):
        try:
            try:
                req = json.loads(await asyncio.wait_for(reader.readline(), 5))
                result = {"result": await self.control(req)}
            except (Exception,) as exc:
                reason = (
                    str(exc)
                    if type(exc) in (RuntimeError, ValueError)
                    else type(exc).__name__
                )
                result = {"error": reason[:120]}
            writer.write((dump(result) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()

    async def serve(self):
        mkdir(HOME)
        with (HOME / "daemon.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, self.stop.set)
            SOCKET.unlink(missing_ok=True)
            server = await asyncio.start_unix_server(self.local, path=SOCKET)
            SOCKET.chmod(0o600)
            try:
                while not self.stop.is_set():
                    if self.transport.reader is None or self.transport.reader.done():
                        for key in list(self.hosts):
                            await self.disable(key)
                        await self.transport.close()
                        self.transport = Transport(self.event)
                        env = {
                            k: v
                            for k, v in os.environ.items()
                            if k
                            in {
                                "HOME",
                                "PATH",
                                "CODEX_HOME",
                                "HTTP_PROXY",
                                "HTTPS_PROXY",
                                "ALL_PROXY",
                                "LANG",
                                "TMPDIR",
                                "NO_PROXY",
                                "SSL_CERT_FILE",
                            }
                        }
                        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                            if k in self.cfg.network:
                                env[k] = self.cfg.network[k]
                        await self.transport.start(env)
                    await self.reconcile()
                    if self.runtime.binding.load() and self.runtime.binding.load().get("enabled"):
                        self.runtime.start_task()
                    elif self.runtime.task and not self.runtime.task.done():
                        await self.runtime.stop_task()
                    await self.journal.sync()
                    with contextlib.suppress(OSError):
                        self.health.sample(self.status())
                    try:
                        await asyncio.wait_for(self.stop.wait(), 4)
                    except TimeoutError:
                        pass
            finally:
                server.close()
                await server.wait_closed()
                for key in list(self.hosts):
                    await self.disable(key)
                from .session_archive import drain

                await drain()
                await self.journal.sync()
                await self.runtime.close()
                await self.transport.close()
                SOCKET.unlink(missing_ok=True)


async def command(op, **kwargs):
    reader, writer = await asyncio.open_unix_connection(SOCKET, limit=LIMIT)
    try:
        writer.write((dump(dict(op=op, **kwargs)) + "\n").encode())
        await writer.drain()
        reply = json.loads(await asyncio.wait_for(reader.readline(), 50))
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"]
    finally:
        writer.close()
