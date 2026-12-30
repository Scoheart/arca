"""Opt-in, least-privilege synchronization with the Agent Gateway cloud UI."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import stat
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import aiohttp

from .api_paths import AGENT_ROOT, SYNC_PATH
from .store import dump, uid

MAX_BODY = 1_048_576
SYNC_TIMEOUT = 32
LONG_POLL_SECONDS = 25
SECRET_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|password|secret)\s*[:=]\s*[^\s,;]+"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bagwd_[A-Za-z0-9_-]{20,}\b"),
)
LOCAL_ACCOUNT_KEY = re.compile(r"[a-f0-9]{20}")


def now_iso():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _is_uuid4(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return False
    return parsed.version == 4 and str(parsed) == value.lower()


def validate_endpoint(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Invalid runtime endpoint")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("https", "http")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (
            parsed.scheme == "http"
            and parsed.hostname.casefold() not in {"localhost", "127.0.0.1", "::1"}
        )
        or parsed.path.rstrip("/") != AGENT_ROOT
    ):
        raise ValueError("Invalid runtime endpoint")
    return urlunsplit((parsed.scheme, parsed.netloc, AGENT_ROOT, "", ""))


def safe_text(value, limit=4000):
    if not isinstance(value, str):
        return ""
    text = value
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text[:limit]


def public_user_text(item):
    if not isinstance(item, dict):
        return ""
    legacy = item.get("text")
    if isinstance(legacy, str) and legacy:
        return legacy
    content = item.get("content")
    if not isinstance(content, list):
        return legacy if isinstance(legacy, str) else ""
    return "\n".join(
        part["text"]
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    )


def safe_approval_command(value):
    """Return only complete, non-sensitive commands suitable for remote approval."""
    if not isinstance(value, str) or not value or len(value) > 2000:
        return None
    if any(pattern.search(value) for pattern in SECRET_PATTERNS):
        return None
    return value


def sync_body(agents, policy_version, events, receipts, limit=MAX_BODY):
    """Build an exact UTF-8 bounded batch without consuming omitted outbox rows."""
    selected_events = list(events)
    selected_receipts = list(receipts)
    body = {
        "version": 1,
        "agents": agents,
        "events": selected_events,
        "receipts": selected_receipts,
        "policyVersion": policy_version,
    }
    while len(dump(body).encode("utf-8")) > limit:
        event_size = (
            len(dump(selected_events[-1]).encode("utf-8")) if selected_events else -1
        )
        receipt_size = (
            len(dump(selected_receipts[-1]).encode("utf-8"))
            if selected_receipts
            else -1
        )
        if event_size < 0 and receipt_size < 0:
            raise RuntimeError("Runtime inventory exceeds sync body limit")
        if receipt_size >= event_size:
            selected_receipts.pop()
        else:
            selected_events.pop()
        body["events"] = selected_events
        body["receipts"] = selected_receipts
    return body


class Binding:
    """Separate mode-0600 cloud token and local-only account scope."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            st = self.path.lstat()
        except FileNotFoundError:
            return None
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_nlink != 1
            or st.st_mode & 0o077
            or st.st_size > 16_384
        ):
            raise ValueError("Unsafe runtime binding")
        value = json.loads(self.path.read_text())
        if not isinstance(value, dict):
            raise ValueError("Invalid runtime binding")
        endpoint = validate_endpoint(value.get("endpoint"))
        for key in ("deviceId", "token", "accountScope"):
            if (
                not isinstance(value.get(key), str)
                or not value[key]
                or len(value[key]) > 512
            ):
                raise ValueError("Invalid runtime binding")
        allowed_agents = value.get("allowedAgents", [])
        cloud_only_agents = value.get("cloudOnlyAgents", [])
        if (
            not isinstance(allowed_agents, list)
            or not all(isinstance(item, str) and item for item in allowed_agents)
            or len(set(allowed_agents)) != len(allowed_agents)
            or not isinstance(cloud_only_agents, list)
            or not all(isinstance(item, str) and item for item in cloud_only_agents)
            or len(set(cloud_only_agents)) != len(cloud_only_agents)
            or not set(cloud_only_agents).issubset(allowed_agents)
        ):
            raise ValueError("Invalid cloud-only agent allowlist")
        host_account = value.get("hostAccountScope")
        host_agent = value.get("hostAccountAgentId")
        if (host_account is None) != (host_agent is None) or (
            host_account is not None
            and (
                not isinstance(host_account, str)
                or not LOCAL_ACCOUNT_KEY.fullmatch(host_account)
                or not isinstance(host_agent, str)
                or host_agent not in allowed_agents
            )
        ):
            raise ValueError("Invalid local Host account scope")
        return {
            **value,
            "endpoint": endpoint,
            "allowedAgents": list(allowed_agents),
            "cloudOnlyAgents": list(cloud_only_agents),
        }

    def save(self, value):
        if not isinstance(value, dict):
            raise ValueError("Invalid runtime binding")
        raw_agents = value.get("allowedAgents", [])
        if not isinstance(raw_agents, list) or not all(
            isinstance(x, str) and x for x in raw_agents
        ):
            raise ValueError("Invalid local agent allowlist")
        raw_cloud_only = value.get("cloudOnlyAgents", [])
        if not isinstance(raw_cloud_only, list) or not all(
            isinstance(x, str) and x for x in raw_cloud_only
        ):
            raise ValueError("Invalid cloud-only agent allowlist")
        raw_models = value.get("allowedModels", {})
        if not isinstance(raw_models, dict):
            raise ValueError("Invalid local model allowlist")
        clean = {
            "endpoint": validate_endpoint(value.get("endpoint")),
            "deviceId": value.get("deviceId"),
            "token": value.get("token"),
            "accountScope": value.get("accountScope"),
            "allowedAgents": sorted(set(raw_agents)),
            "cloudOnlyAgents": sorted(set(raw_cloud_only)),
            "allowedModels": raw_models,
            "shareContent": value.get("shareContent") is True,
            "enabled": value.get("enabled") is True,
        }
        for key in ("deviceId", "token", "accountScope"):
            if (
                not isinstance(clean[key], str)
                or not clean[key]
                or len(clean[key]) > 512
            ):
                raise ValueError("Invalid runtime binding")
        if not all(isinstance(x, str) and x for x in clean["allowedAgents"]):
            raise ValueError("Invalid local agent allowlist")
        if not set(clean["cloudOnlyAgents"]).issubset(clean["allowedAgents"]):
            raise ValueError("Invalid cloud-only agent allowlist")
        if ("hostAccountScope" in value) != ("hostAccountAgentId" in value):
            raise ValueError("Invalid local Host account scope")
        if "hostAccountScope" in value:
            clean["hostAccountScope"] = value["hostAccountScope"]
            clean["hostAccountAgentId"] = value["hostAccountAgentId"]
            if (
                not isinstance(clean["hostAccountScope"], str)
                or not LOCAL_ACCOUNT_KEY.fullmatch(clean["hostAccountScope"])
                or not isinstance(clean["hostAccountAgentId"], str)
                or clean["hostAccountAgentId"] not in clean["allowedAgents"]
            ):
                raise ValueError("Invalid local Host account scope")
        if any(
            key not in clean["allowedAgents"]
            or not isinstance(models, list)
            or not all(isinstance(model, str) and model for model in models)
            for key, models in clean["allowedModels"].items()
        ):
            raise ValueError("Invalid local model allowlist")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.parent.chmod(0o700)
        temporary = self.path.with_name(self.path.name + ".tmp-" + uid())
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as out:
                out.write(dump(clean))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self.path)
            self.path.chmod(0o600)
        finally:
            temporary.unlink(missing_ok=True)

    def clear(self):
        self.path.unlink(missing_ok=True)


class Outbox:
    """Durable, idempotent event and command receipt queue."""

    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        self.db = sqlite3.connect(path, timeout=5)
        os.chmod(path, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, body TEXT NOT NULL, created REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, body TEXT NOT NULL, created REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, result TEXT);
          CREATE TABLE IF NOT EXISTS policies(agent_id TEXT PRIMARY KEY, body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS remote_threads(agent_id TEXT NOT NULL, thread_id TEXT NOT NULL, task_id TEXT NOT NULL, PRIMARY KEY(agent_id,thread_id));
          CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(commands)")}
        if "result" not in columns:
            self.db.execute("ALTER TABLE commands ADD COLUMN result TEXT")
        self.db.commit()

    def close(self):
        self.db.close()

    def add_event(self, event):
        if not isinstance(event, dict) or not isinstance(event.get("id"), str):
            raise ValueError("Invalid runtime event")
        if not _is_uuid4(event["id"]):
            raise ValueError("Invalid runtime event ID")
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO events VALUES(?,?,?)",
                (event["id"], dump(event), time.time()),
            )

    def add_receipt(self, receipt):
        if not isinstance(receipt, dict) or not isinstance(receipt.get("id"), str):
            raise ValueError("Invalid runtime receipt")
        if not _is_uuid4(receipt["id"]):
            raise ValueError("Invalid runtime receipt ID")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO receipts VALUES(?,?,?)",
                (receipt["id"], dump(receipt), time.time()),
            )

    def pending(self, limit=100):
        events = [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT body FROM events ORDER BY created,id LIMIT ?", (limit,)
            )
        ]
        receipts = [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT body FROM receipts ORDER BY created,id LIMIT ?", (limit,)
            )
        ]
        return events, receipts

    def acknowledge(self, ids):
        if not isinstance(ids, list):
            return
        values = [
            (value,) for value in ids if isinstance(value, str) and len(value) <= 512
        ]
        with self.db:
            self.db.executemany("DELETE FROM events WHERE id=?", values)
            self.db.executemany("DELETE FROM receipts WHERE id=?", values)

    def accept_command(self, ident, command):
        if not _is_uuid4(ident):
            return False
        summary = {
            key: command[key]
            for key in (
                "id",
                "type",
                "taskId",
                "agentId",
                "threadId",
                "turnId",
                "approvalId",
                "expiresAt",
            )
            if key in command
        }
        with self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO commands(id,body,status,created,result) VALUES(?,?,?,?,NULL)",
                (ident, dump(summary), "received", time.time()),
            )
        return cursor.rowcount == 1

    def command_status(self, ident, status, result=None):
        with self.db:
            self.db.execute(
                "UPDATE commands SET status=?,result=? WHERE id=?",
                (status, dump(result) if result is not None else None, ident),
            )

    def receipt(self, ident):
        row = self.db.execute(
            "SELECT body FROM receipts WHERE id=?", (ident,)
        ).fetchone()
        if row:
            return json.loads(row[0])
        row = self.db.execute(
            "SELECT result FROM commands WHERE id=?", (ident,)
        ).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def policies(self):
        return {
            row[0]: json.loads(row[1])
            for row in self.db.execute("SELECT agent_id,body FROM policies")
        }

    def save_policy(self, policy):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO policies VALUES(?,?)",
                (policy["agentId"], dump(policy)),
            )

    def replace_policies(self, policies, version):
        with self.db:
            self.db.execute("DELETE FROM policies")
            self.db.executemany(
                "INSERT INTO policies VALUES(?,?)",
                [(key, dump(value)) for key, value in policies.items()],
            )
            self.db.execute(
                "INSERT OR REPLACE INTO metadata VALUES('policyVersion',?)",
                (str(version),),
            )

    def policy_version(self):
        row = self.db.execute(
            "SELECT value FROM metadata WHERE key='policyVersion'"
        ).fetchone()
        return int(row[0]) if row and row[0].isdigit() else 0

    def unfinished_commands(self):
        return [
            (row[0], json.loads(row[1]))
            for row in self.db.execute(
                "SELECT id,body FROM commands WHERE status='received'"
            )
        ]

    def save_thread(self, agent_id, thread_id, task_id):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO remote_threads VALUES(?,?,?)",
                (agent_id, thread_id, task_id),
            )

    def remote_thread(self, agent_id, thread_id):
        return (
            self.db.execute(
                "SELECT 1 FROM remote_threads WHERE agent_id=? AND thread_id=?",
                (agent_id, thread_id),
            ).fetchone()
            is not None
        )

    def bind_device(self, device_id, account_scope):
        previous = dict(
            self.db.execute(
                "SELECT key,value FROM metadata WHERE key IN ('deviceId','accountScope')"
            )
        )
        if (
            previous.get("deviceId") != device_id
            or previous.get("accountScope") != account_scope
        ):
            with self.db:
                for table in (
                    "events",
                    "receipts",
                    "commands",
                    "policies",
                    "remote_threads",
                ):
                    self.db.execute("DELETE FROM " + table)
                self.db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('deviceId',?)", (device_id,)
                )
                self.db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('accountScope',?)",
                    (account_scope,),
                )

    def clear_device(self):
        with self.db:
            for table in (
                "events",
                "receipts",
                "commands",
                "policies",
                "remote_threads",
                "metadata",
            ):
                self.db.execute("DELETE FROM " + table)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RuntimeUnauthorized(RuntimeError):
    pass


class SyncClient:
    def __init__(self, binding, timeout=SYNC_TIMEOUT):
        self.binding = binding
        self.url = validate_endpoint(binding.get("endpoint")) + SYNC_PATH
        self.timeout = timeout
        self.opener = build_opener(_NoRedirect())

    def post(self, body):
        url = self.url
        payload = dump(body).encode("utf-8")
        if len(payload) > MAX_BODY:
            raise RuntimeError("Runtime sync request too large")
        request = Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": "Bearer " + self.binding["token"],
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                if response.geturl() != url or response.status != 200:
                    raise RuntimeError("Runtime sync rejected")
                raw = response.read(MAX_BODY + 1)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeUnauthorized("Runtime device revoked") from None
            if exc.code in (301, 302, 303, 307, 308):
                raise RuntimeError("Runtime sync redirect rejected") from None
            raise RuntimeError("Runtime sync rejected") from None
        except (OSError, URLError, TimeoutError):
            raise RuntimeError("Runtime sync unavailable") from None
        if len(raw) > MAX_BODY:
            raise RuntimeError("Runtime sync response too large")
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            raise RuntimeError("Invalid runtime sync response") from None
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("ack", []), list)
            or not isinstance(value.get("commands", []), list)
            or not isinstance(value.get("policies", []), list)
        ):
            raise RuntimeError("Invalid runtime sync response")
        return value

    async def post_async(self, body):
        url = self.url
        payload = dump(body).encode("utf-8")
        if len(payload) > MAX_BODY:
            raise RuntimeError("Runtime sync request too large")
        timeout = aiohttp.ClientTimeout(
            total=self.timeout, connect=5, sock_read=self.timeout
        )
        try:
            async with aiohttp.ClientSession(
                timeout=timeout, trust_env=True
            ) as session:
                async with session.post(
                    url,
                    data=payload,
                    headers={
                        "Authorization": "Bearer " + self.binding["token"],
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    allow_redirects=False,
                ) as response:
                    if response.status in (401, 403):
                        raise RuntimeUnauthorized("Runtime device revoked")
                    if response.status in (301, 302, 303, 307, 308):
                        raise RuntimeError("Runtime sync redirect rejected")
                    if response.status != 200 or str(response.url) != url:
                        raise RuntimeError("Runtime sync rejected")
                    chunks = []
                    size = 0
                    async for chunk in response.content.iter_chunked(65_536):
                        size += len(chunk)
                        if size > MAX_BODY:
                            raise RuntimeError("Runtime sync response too large")
                        chunks.append(chunk)
                    raw = b"".join(chunks)
        except (TimeoutError, aiohttp.ClientError, OSError):
            raise RuntimeError("Runtime sync unavailable") from None
        if len(raw) > MAX_BODY:
            raise RuntimeError("Runtime sync response too large")
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            raise RuntimeError("Invalid runtime sync response") from None
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("ack", []), list)
            or not isinstance(value.get("commands", []), list)
            or not isinstance(value.get("policies", []), list)
        ):
            raise RuntimeError("Invalid runtime sync response")
        return value


def apply_policy(binding, agent_id, policy, local_models):
    """Cloud may narrow a local agent/model allowlist, never widen it."""
    allowed_agents = set(binding.get("allowedAgents", []))
    if (
        agent_id not in allowed_agents
        or not isinstance(policy, dict)
        or policy.get("agentId") != agent_id
    ):
        return {"agentId": agent_id, "enabled": False, "allowedModels": []}
    local = set(binding.get("allowedModels", {}).get(agent_id, local_models))
    remote = policy.get("allowedModels", [])
    if not isinstance(remote, list) or any(not isinstance(x, str) for x in remote):
        remote = []
    if not remote:
        remote = list(local)
    return {
        "agentId": agent_id,
        "enabled": policy.get("enabled") is True and agent_id in allowed_agents,
        "allowedModels": sorted(local.intersection(remote).intersection(local_models)),
    }


def local_agent(profile, host, binding, models, capabilities):
    agent_id = profile.key
    allowed = agent_id in set(binding.get("allowedAgents", []))
    if agent_id in binding.get("allowedModels", {}):
        models = [
            model
            for model in models
            if model in set(binding["allowedModels"][agent_id])
        ]
    available = profile_available(profile)
    enabled = bool(allowed and host is not None and available)
    return {
        "id": agent_id,
        "name": profile.label,
        "kind": profile.kind,
        "status": "available" if host is not None and available else "disabled",
        "models": sorted(set(models)),
        "capabilities": sorted(set(capabilities)),
        "active": len(host.active) if host else 0,
        "available": available,
        "enabled": enabled,
    }


def profile_available(profile):
    if profile.kind == "echo":
        return True
    if not isinstance(profile.command, str) or not profile.command:
        return False
    command = Path(profile.command)
    if not command.is_file():
        return False
    if command.suffix.casefold() in {".js", ".cjs", ".mjs"}:
        from .config import binary_path

        return bool(binary_path("node"))
    return os.access(command, os.X_OK)


def turn_event(
    agent_id,
    thread_id,
    turn_id,
    status,
    *,
    task_id=None,
    model=None,
    title=None,
    user_text=None,
    assistant_text=None,
    request_ids=None,
    duration_ms=None,
):
    value = {
        "id": uid(),
        "type": "turn",
        "agentId": agent_id,
        "threadId": thread_id,
        "turnId": turn_id,
        "status": status,
        "at": now_iso(),
    }
    for key, item in (
        ("taskId", task_id),
        ("model", model),
        ("title", title),
        ("userText", user_text),
        ("assistantText", assistant_text),
        ("durationMs", duration_ms),
    ):
        if item is not None:
            value[key] = item
    if request_ids:
        value["requestIds"] = list(dict.fromkeys(request_ids))[:64]
    return value


def approval_event(
    agent_id,
    thread_id,
    turn_id,
    approval_id,
    command,
    expires_at,
    *,
    task_id=None,
    status="pending",
):
    value = {
        "id": uid(),
        "type": "approval",
        "agentId": agent_id,
        "threadId": thread_id,
        "turnId": turn_id,
        "approvalId": approval_id,
        "command": safe_text(command, 2000),
        "expiresAt": expires_at,
        "status": status,
        "at": now_iso(),
    }
    if task_id is not None:
        value["taskId"] = task_id
    return value


class RuntimeConnection:
    """Private Host listener for commands accepted through the cloud device."""

    def __init__(self, runtime, host, agent_id, task_id=None):
        self.runtime = runtime
        self.host = host
        self.agent_id = agent_id
        self.task_id = task_id
        self.thread_id = None
        self.turn_id = None
        self.request_ids = []
        self.closed = False

    async def __call__(self, message):
        if self.closed or not isinstance(message, dict):
            return
        method = message.get("method")
        params = message.get("params") or {}
        if method == "turn/started":
            self.thread_id = params.get("threadId")
            turn = params.get("turn") or {}
            self.turn_id = turn.get("id")
            self.runtime.turn_notice(self, "inProgress", turn)
        elif method == "turn/completed":
            self.thread_id = params.get("threadId", self.thread_id)
            turn = params.get("turn") or {}
            self.turn_id = turn.get("id", self.turn_id)
            self.runtime.turn_notice(self, turn.get("status", "completed"), turn)
        elif method == "item/commandExecution/requestApproval":
            approval_id = message.get("id")
            if isinstance(approval_id, str):
                self.runtime.approval_notice(self, approval_id, params)
        elif method == "serverRequest/resolved":
            request_id = params.get("requestId")
            if isinstance(request_id, str):
                self.runtime.approval_resolved(self, request_id)

    def request_id(self, request_id):
        valid = _is_uuid4(request_id)
        if valid:
            if request_id not in self.request_ids and len(self.request_ids) < 64:
                self.request_ids.append(request_id)

    def close(self):
        self.closed = True
        self.host.disconnect(self)


class Runtime:
    def __init__(self, service, home):
        self.service = service
        self.binding = Binding(Path(home) / "runtime-binding.json")
        self.outbox = Outbox(Path(home) / "runtime.sqlite3")
        self.task = None
        self.last_sync_at = None
        self.sync_failures = 0
        self.policies = self.outbox.policies()
        self.connections = {}
        self.approvals = {}
        self.cloud_only_hosts = {}
        self.cloud_only_errors = {}
        self.wake_event = asyncio.Event()
        for ident, _command in self.outbox.unfinished_commands():
            result = {
                "id": ident,
                "status": "rejected",
                "error": "Command interrupted during restart",
            }
            self.outbox.add_receipt(result)
            self.outbox.command_status(ident, "finished", result)

    def status(self):
        value = self.binding.load()
        host_account_validated = bool(
            value and self._cloud_account_donor(value)[1] is None
        )
        return {
            "connected": bool(
                value and value.get("enabled") and self.task and not self.task.done()
            ),
            "bound": bool(value),
            "protocolVersion": 2,
            "lastSyncAt": self.last_sync_at,
            "syncFailures": self.sync_failures,
            "pendingApprovals": len(self.approvals),
            "cloudActive": {k: len(h.active) for k, h in self.cloud_only_hosts.items()},
            "cloudModels": {
                key: self.effective_policy(key, value)["allowedModels"]
                for key in (value or {}).get("allowedAgents", [])
                if key in self.policies and key in self.service.cfg.profiles
            },
            "policyEnabled": {
                key: self.policies[key]["enabled"]
                for key in (value or {}).get("allowedAgents", [])
                if key in self.policies
            },
            "consoleOrigin": self.console_origin(value),
            "deviceId": value.get("deviceId") if value else None,
            "allowedAgents": value.get("allowedAgents", []) if value else [],
            "cloudOnlyAgents": value.get("cloudOnlyAgents", []) if value else [],
            "cloudOnlyErrors": dict(self.cloud_only_errors),
            "hostAccountValidated": host_account_validated,
            "shareContent": value.get("shareContent", False) if value else False,
            "pendingEvents": len(self.outbox.pending()[0]),
            "pendingReceipts": len(self.outbox.pending()[1]),
        }

    @staticmethod
    def console_origin(value):
        url = urlsplit((value or {}).get("endpoint", ""))
        if url.scheme == "https" and url.hostname and not url.username and not url.password:
            return f"https://{url.netloc}"
        return None

    async def configure(self, action, value=None):
        if action == "status":
            return self.status()
        current = self.binding.load()
        if action == "bind":
            if current:
                raise ValueError("Runtime device is already bound")
            self.binding.save(value)
            self.outbox.bind_device(value["deviceId"], value["accountScope"])
        elif action == "connect":
            if not current:
                raise ValueError("Runtime device is not bound")
            current["enabled"] = True
            self.binding.save(current)
        elif action == "disconnect":
            if current:
                current["enabled"] = False
                self.binding.save(current)
        elif action == "unbind":
            self.binding.clear()
        else:
            raise ValueError("Unknown runtime action")
        await self.stop_task()
        self.last_sync_at = None
        self.sync_failures = 0
        if action in {"disconnect", "unbind"}:
            self.close_connections()
        if action == "unbind":
            self.outbox.clear_device()
            await self.close_cloud_only_hosts()
        current = self.binding.load()
        if current and current.get("enabled"):
            self.start_task()
        return self.status()

    def start_task(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(), name="agw-runtime-sync")

    def wake(self):
        self.wake_event.set()

    async def stop_task(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def close_connections(self):
        for connection in tuple(self.connections.values()):
            connection.close()
        self.connections.clear()
        self.approvals.clear()

    async def close(self):
        await self.stop_task()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        self.close_connections()
        await self.close_cloud_only_hosts()
        self.outbox.close()

    def host_for(self, agent_id):
        return self.service.hosts.get(agent_id) or self.cloud_only_hosts.get(agent_id)

    async def close_cloud_only_hosts(self, agents=None):
        selected = set(agents) if agents is not None else set(self.cloud_only_hosts)
        for agent_id in tuple(selected):
            host = self.cloud_only_hosts.pop(agent_id, None)
            self.cloud_only_errors.pop(agent_id, None)
            if host:
                await host.close()

    def _cloud_account_donor(self, binding):
        allowed = set(binding.get("allowedAgents", []))
        cloud_only = set(binding.get("cloudOnlyAgents", []))
        anchor_id = binding.get("hostAccountAgentId")
        anchor_account = binding.get("hostAccountScope")
        hosts = self.service.hosts
        if anchor_id is not None or anchor_account is not None:
            host = hosts.get(anchor_id) if isinstance(anchor_id, str) else None
            if (
                host is None
                or anchor_id not in allowed
                or anchor_id in cloud_only
                or anchor_id not in getattr(self.service.cfg, "enabled", set())
                or not isinstance(getattr(host, "status", None), dict)
                or host.status.get("status") != "connected"
                or getattr(host, "account", None) != anchor_account
            ):
                return None, "account_mismatch"
            if not isinstance(anchor_account, str) or not LOCAL_ACCOUNT_KEY.fullmatch(
                anchor_account
            ):
                return None, "account_mismatch"
            return (anchor_id, host), None

        donor_candidates = sorted(
            binding.get("allowedAgents", []),
            key=lambda agent_id: (agent_id != "freehand", agent_id),
        )
        for agent_id in donor_candidates:
            if agent_id in cloud_only or agent_id not in getattr(
                self.service.cfg, "enabled", set()
            ):
                continue
            host = hosts.get(agent_id)
            account = getattr(host, "account", None) if host else None
            if (
                host
                and isinstance(getattr(host, "status", None), dict)
                and host.status.get("status") == "connected"
                and isinstance(account, str)
                and LOCAL_ACCOUNT_KEY.fullmatch(account)
            ):
                current = self.binding.load()
                if current and current.get("deviceId") == binding.get("deviceId"):
                    current["hostAccountAgentId"] = agent_id
                    current["hostAccountScope"] = account
                    self.binding.save(current)
                binding["hostAccountAgentId"] = agent_id
                binding["hostAccountScope"] = account
                return (agent_id, host), None
        return None, "account_unavailable"

    async def ensure_cloud_only_hosts(self, binding):
        """Create only explicitly bound cloud-only Hosts, without Remote registration."""
        raw_cloud_only = binding.get("cloudOnlyAgents", [])
        allowed = set(binding.get("allowedAgents", []))
        if (
            not isinstance(raw_cloud_only, list)
            or not all(isinstance(item, str) for item in raw_cloud_only)
            or len(set(raw_cloud_only)) != len(raw_cloud_only)
            or not set(raw_cloud_only).issubset(allowed)
        ):
            self.cloud_only_errors = {"binding": "invalid_allowlist"}
            await self.close_cloud_only_hosts()
            return

        requested = set(raw_cloud_only)
        await self.close_cloud_only_hosts(set(self.cloud_only_hosts) - requested)
        donor, account_error = self._cloud_account_donor(binding)
        if account_error:
            self.cloud_only_errors = {agent_id: account_error for agent_id in requested}
            await self.close_cloud_only_hosts()
            return
        if not requested:
            return
        _donor_id, donor_host = donor
        account = donor_host.account
        self.cloud_only_errors = {}

        from .engine import Host

        for agent_id in sorted(requested):
            if agent_id not in self.service.cfg.profiles:
                self.cloud_only_errors[agent_id] = "profile_missing"
                await self.close_cloud_only_hosts({agent_id})
                continue
            if agent_id in getattr(self.service.cfg, "enabled", set()):
                await self.close_cloud_only_hosts({agent_id})
                continue
            if agent_id in self.service.hosts:
                await self.close_cloud_only_hosts({agent_id})
                continue
            profile = self.service.cfg.profiles[agent_id]
            if profile.kind == "echo" or not profile_available(profile):
                self.cloud_only_errors[agent_id] = "profile_unavailable"
                await self.close_cloud_only_hosts({agent_id})
                continue
            existing = self.cloud_only_hosts.get(agent_id)
            if existing:
                if existing.account == account:
                    continue
                await self.close_cloud_only_hosts({agent_id})
            try:
                host = Host(
                    self.service.cfg,
                    profile,
                    account,
                    dict(donor_host.status),
                    active_count=getattr(self.service, "admission_count", getattr(self.service, "active_count", None)),
                )
                host.on_turn_finished = getattr(self.service, "turn_finished", None)
                host.on_timing = getattr(self.service, "timing", None)
                host.on_request_id = getattr(
                    self.service, "runtime_request_id", None
                )
                self.cloud_only_hosts[agent_id] = host
                host.discovery.start()
            except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                self.cloud_only_errors[agent_id] = type(exc).__name__
                host = self.cloud_only_hosts.pop(agent_id, None)
                if host:
                    await host.close()

    def agents(self, binding):
        from importlib import import_module

        from .catalog import ADAPTERS

        result = []
        for key, profile in self.service.cfg.profiles.items():
            if key not in set(binding.get("allowedAgents", [])):
                continue
            host = self.service.hosts.get(key)
            if host is None:
                host = self.cloud_only_hosts.get(key)
            models = list(profile.catalog)
            adapter = ADAPTERS[profile.kind]
            backend = getattr(
                import_module("." + adapter.module, "agw"), adapter.worker
            )
            result.append(
                local_agent(profile, host, binding, models, backend.capabilities)
            )
        return result

    def effective_policy(self, agent_id, binding):
        profile = self.service.cfg.profiles.get(agent_id)
        host = self.host_for(agent_id)
        models = list(profile.catalog) if profile else []
        remote = self.policies.get(agent_id, {})
        policy = apply_policy(binding, agent_id, remote, models)
        policy["enabled"] = bool(
            policy["enabled"]
            and host is not None
            and profile
            and profile_available(profile)
        )
        return policy

    async def run(self):
        while True:
            binding = self.binding.load()
            if not binding or not binding.get("enabled"):
                return
            await self.ensure_cloud_only_hosts(binding)
            self.wake_event.clear()
            events, receipts = self.outbox.pending()
            body = sync_body(
                self.agents(binding), self.outbox.policy_version(), events, receipts
            )
            events, receipts = body["events"], body["receipts"]
            sync_task = asyncio.create_task(SyncClient(binding).post_async(body))
            wake_task = asyncio.create_task(self.wake_event.wait())
            try:
                done, _pending = await asyncio.wait(
                    (sync_task, wake_task), return_when=asyncio.FIRST_COMPLETED
                )
                if wake_task in done and sync_task not in done:
                    sync_task.cancel()
                    await asyncio.gather(sync_task, return_exceptions=True)
                    continue
                result = sync_task.result()
                sent_ids = {row["id"] for row in (*events, *receipts)}
                self.outbox.acknowledge(
                    [ident for ident in result.get("ack", []) if ident in sent_ids]
                )
                commands = self.apply_response(result, binding, strict=True)
                self.last_sync_at = now_iso()
                self.sync_failures = 0
                for command in commands:
                    await self.command(command, binding)
            except asyncio.CancelledError:
                raise
            except RuntimeUnauthorized:
                self.last_sync_at = None
                self.sync_failures = 0
                self.binding.clear()
                self.close_connections()
                self.outbox.clear_device()
                await self.close_cloud_only_hosts()
                return
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                self.sync_failures += 1
                await asyncio.sleep(5)
            finally:
                for pending_task in (sync_task, wake_task):
                    if not pending_task.done():
                        pending_task.cancel()
                await asyncio.gather(sync_task, wake_task, return_exceptions=True)

    def apply_response(self, result, binding, *, strict=False):
        def invalid():
            if strict:
                raise ValueError("Invalid sync response")
            return []

        if not isinstance(result.get("commands", []), list):
            return invalid()
        version = result.get("policyVersion")
        current = self.outbox.policy_version()
        if type(version) is not int or version < current:
            return invalid()
        remote_policies = result.get("policies", [])
        if not isinstance(remote_policies, list):
            return invalid()
        policies = {}
        seen = set()
        for remote in remote_policies:
            if (
                not isinstance(remote, dict)
                or not isinstance(remote.get("agentId"), str)
                or type(remote.get("enabled")) is not bool
                or not isinstance(remote.get("allowedModels"), list)
                or any(not isinstance(model, str) for model in remote["allowedModels"])
                or remote["agentId"] in seen
            ):
                return invalid()
            agent_id = remote["agentId"]
            seen.add(agent_id)
            policies[agent_id] = {
                "agentId": agent_id,
                "enabled": remote["enabled"],
                "allowedModels": list(remote["allowedModels"]),
            }
        for agent_id in binding.get("allowedAgents", []):
            if agent_id not in policies:
                policies[agent_id] = {
                    "agentId": agent_id,
                    "enabled": False,
                    "allowedModels": [],
                }
        self.outbox.replace_policies(policies, version)
        self.policies = policies
        return result.get("commands", [])

    def turn_notice(self, connection, status, turn):
        thread_id, turn_id = connection.thread_id, turn.get("id") or connection.turn_id
        if not isinstance(thread_id, str) or not isinstance(turn_id, str):
            return
        connection.turn_id = turn_id
        host = self.host_for(connection.agent_id)
        model = turn.get("model")
        meta = None
        if host:
            try:
                meta = host.store.read(thread_id)[0]
            except (ValueError, OSError):
                meta = None
        if not model and meta:
            model = meta.get("model")
        value = turn_event(
            connection.agent_id,
            thread_id,
            turn_id,
            status,
            task_id=connection.task_id,
            model=model,
            request_ids=connection.request_ids,
            duration_ms=turn.get("durationMs"),
        )
        connection.request_ids.clear()
        binding = self.binding.load() or {}
        if not binding.get("enabled"):
            return
        if status != "inProgress" and binding.get("shareContent") is True:
            if host:
                stored = next(
                    (
                        row
                        for row in host.store.turns(thread_id)
                        if row.get("id") == turn_id
                    ),
                    {},
                )
                user = next(
                    (
                        public_user_text(item)
                        for item in stored.get("items", [])
                        if isinstance(item, dict) and item.get("type") == "userMessage"
                    ),
                    "",
                )
                answer = "\n".join(
                    item["text"]
                    for item in stored.get("items", [])
                    if isinstance(item, dict)
                    and item.get("type") == "agentMessage"
                    and isinstance(item.get("text"), str)
                )
                value["userText"] = safe_text(user)
                value["assistantText"] = safe_text(answer)
                if meta and meta.get("name"):
                    value["title"] = safe_text(meta["name"], 160)
        self.outbox.add_event(value)
        self.wake()

    def approval_notice(self, connection, approval_id, params):
        if (
            not isinstance(params, dict)
            or not isinstance(params.get("threadId"), str)
            or not isinstance(params.get("turnId"), str)
        ):
            return
        command = safe_approval_command(params.get("command"))
        try:
            if (
                not isinstance(approval_id, str)
                or not approval_id.startswith("agw-")
                or not _is_uuid4(approval_id[4:])
            ):
                return
        except (ValueError, TypeError, AttributeError):
            return
        if command is None:
            return
        if not (self.binding.load() or {}).get("enabled"):
            return
        expiry = datetime.now(UTC).timestamp() + self.service.cfg.approval
        expires_at = (
            datetime.fromtimestamp(expiry, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        self.approvals[approval_id] = (
            connection,
            params["threadId"],
            params["turnId"],
            expiry,
            command,
            expires_at,
        )
        self.outbox.add_event(
            approval_event(
                connection.agent_id,
                params["threadId"],
                params["turnId"],
                approval_id,
                command,
                expires_at,
                task_id=connection.task_id,
            )
        )
        self.wake()

    def approval_resolved(self, connection, approval_id, status="expired"):
        entry = self.approvals.get(approval_id)
        if entry and entry[0] is connection:
            self.outbox.add_event(
                approval_event(
                    connection.agent_id,
                    entry[1],
                    entry[2],
                    approval_id,
                    entry[4],
                    entry[5],
                    task_id=connection.task_id,
                    status=status,
                )
            )
            self.approvals.pop(approval_id, None)
            self.wake()

    @staticmethod
    def _expires(value):
        if not isinstance(value, str) or len(value) > 64:
            return 0
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.tzinfo else 0
        except (ValueError, OverflowError):
            return 0

    async def command(self, command, binding):
        if not isinstance(command, dict) or not isinstance(command.get("id"), str):
            return
        ident = command["id"]
        if not self.outbox.accept_command(ident, command):
            receipt = self.outbox.receipt(ident)
            if receipt:
                self.outbox.add_receipt(receipt)
                self.wake()
                return
            if not _is_uuid4(ident):
                return
            self.outbox.add_receipt(
                {"id": ident, "status": "rejected", "error": "Invalid command"}
            )
            self.wake()
            return
        receipt = {"id": ident, "status": "rejected", "error": "Command rejected"}
        try:
            if self._expires(command.get("expiresAt")) <= datetime.now(UTC).timestamp():
                raise ValueError("Command expired")
            agent_id = command.get("agentId")
            profile = self.service.cfg.profiles.get(agent_id)
            host = self.host_for(agent_id)
            policy = (
                self.effective_policy(agent_id, binding)
                if isinstance(agent_id, str) and profile
                else None
            )
            if not profile or not host or not policy or not policy["enabled"]:
                raise ValueError("Agent unavailable")
            kind = command.get("type")
            if kind == "start":
                prompt = command.get("prompt")
                model = command.get("model")
                if model is None:
                    model = profile.default
                task_id = command.get("taskId")
                if (
                    not isinstance(prompt, str)
                    or not prompt.strip()
                    or len(prompt) > 100_000
                ):
                    raise ValueError("Invalid prompt")
                if not isinstance(model, str) or model not in policy["allowedModels"]:
                    raise ValueError("Model not allowed")
                if task_id is not None and (
                    not isinstance(task_id, str) or len(task_id) > 512
                ):
                    raise ValueError("Invalid task")
                requested_thread = command.get("threadId")
                if requested_thread and not self.outbox.remote_thread(
                    agent_id, requested_thread
                ):
                    raise ValueError("Thread is not owned by this device")
                connection = (
                    self.connections.get((agent_id, requested_thread))
                    if isinstance(requested_thread, str)
                    else None
                )
                if connection is None:
                    connection = RuntimeConnection(self, host, agent_id, task_id)
                if requested_thread:
                    thread_id = requested_thread
                    await host.request(
                        connection, "thread/resume", {"threadId": thread_id}
                    )
                else:
                    started = await host.request(
                        connection, "thread/start", {"model": model}
                    )
                    thread_id = started["thread"]["id"]
                connection.thread_id = thread_id
                connection.task_id = task_id
                self.outbox.save_thread(agent_id, thread_id, task_id)
                self.connections[(agent_id, thread_id)] = connection
                turn = await host.request(
                    connection,
                    "turn/start",
                    {
                        "threadId": thread_id,
                        "model": model,
                        "clientUserMessageId": ident,
                        "input": [{"type": "text", "text": prompt}],
                    },
                )
                turn_id = turn["turn"]["id"]
                connection.turn_id = turn_id
                receipt = {
                    "id": ident,
                    "status": "accepted",
                    "threadId": thread_id,
                    "turnId": turn_id,
                }
            elif kind == "cancel":
                thread_id, turn_id = command.get("threadId"), command.get("turnId")
                connection = self.connections.get((agent_id, thread_id))
                if (
                    not connection
                    or connection.turn_id != turn_id
                    or thread_id not in host.active
                    or (
                        connection.task_id is not None
                        and command.get("taskId") != connection.task_id
                    )
                ):
                    raise ValueError("Turn is not active")
                await host.request(
                    connection,
                    "turn/interrupt",
                    {"threadId": thread_id, "turnId": turn_id},
                )
                receipt = {
                    "id": ident,
                    "status": "accepted",
                    "threadId": thread_id,
                    "turnId": turn_id,
                }
            elif kind == "approve":
                approval_id = command.get("approvalId")
                entry = self.approvals.get(approval_id)
                decision = command.get("decision")
                if (
                    decision not in {"accept", "decline"}
                    or not entry
                    or entry[0].agent_id != agent_id
                ):
                    raise ValueError("Approval is not pending")
                expiry = self._expires(command.get("expiresAt"))
                if (
                    command.get("threadId") != entry[1]
                    or command.get("turnId") != entry[2]
                    or (
                        entry[0].task_id is not None
                        and command.get("taskId") != entry[0].task_id
                    )
                    or expiry > entry[3]
                    or expiry <= datetime.now(UTC).timestamp()
                ):
                    raise ValueError("Approval expired or mismatched")
                pending = host.approvals.get(approval_id)
                if not pending or pending[0] is not entry[0] or pending[1].done():
                    raise ValueError("Approval is no longer pending")
                host.approval_response(
                    entry[0], {"id": approval_id, "result": {"decision": decision}}
                )
                self.approval_resolved(
                    entry[0], approval_id, "accepted" if decision == "accept" else "declined"
                )
                receipt = {
                    "id": ident,
                    "status": "accepted",
                    "threadId": entry[1],
                    "turnId": entry[2],
                }
            else:
                raise ValueError("Command type not allowed")
        except (ValueError, RuntimeError, KeyError, TypeError, OSError):
            pass
        self.outbox.add_receipt(receipt)
        self.outbox.command_status(ident, "finished", receipt)
        self.wake()
