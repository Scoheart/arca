"""Bounded diagnostics. Never retain request data, transcript items or identifiers."""

import asyncio
from collections import OrderedDict, deque
import contextlib
import json
import os
from secrets import token_hex
import sqlite3
import stat
import tempfile
import time

from .backend import ModelRequestError, FreehandTurnError
from .dispatch import SAFE, method_name
from . import diagnostics
from .history import History, RETENTION_MS


NOTICES = frozenset(
    {
        "thread/started",
        "thread/reverted",
        "thread/tokenUsage/updated",
        "thread/deleted",
        "thread/goal/updated",
        "thread/goal/cleared",
        "thread/attachment/updated",
        "thread/prediction/updated",
        "skills/changed",
        "thread/status/changed",
        "thread/settings/updated",
        "thread/name/updated",
        "thread/section/changed",
        "thread/project/updated",
        "command/exec/outputDelta",
        "process/outputDelta",
        "process/exited",
        "fs/changed",
        "thread/queue/changed",
        "thread/archived",
        "thread/unarchived",
        "turn/started",
        "turn/completed",
        "item/started",
        "item/completed",
        "item/agentMessage/delta",
        "item/reasoning/summaryPartAdded",
        "item/reasoning/summaryTextDelta",
        "item/commandExecution/outputDelta",
        "item/commandExecution/requestApproval",
        "serverRequest/resolved",
        "error",
    }
)
TIMINGS = frozenset(
    {
        "turn/admitted",
        "turn/replyReleased",
        "turn/saved",
        "worker/resumeRequested",
        "worker/submitted",
        "worker/returned",
        "approval/accepted",
        "approval/declined",
        "approval/unavailable",
        "worker/starting",
        "worker/created",
        "worker/reused",
        "worker/spawned",
        "worker/prepared",
        "worker/running",
        "worker/firstEvent",
        "worker/sessionBound",
        "worker/configured",
        "worker/initializing",
        "worker/sessionLoaded",
        "worker/ready",
        "context/starting",
        "context/hintTimeout",
        "context/ready",
        "worker/firstText",
        "tool/previewTruncated",
        "codemode/started",
        "codemode/completed",
        "codemode/failed",
        "codemode/interrupted",
        "mcp/interrupted",
        "omni/interrupted",
        "omni/started",
        "omni/completed",
        "omni/failed",
        "mcp/started",
        "mcp/completed",
        "mcp/failed",
        "model/request",
        "model/headers",
        "model/rejected",
        "model/cooldown",
        "model/retry",
        "context/compacting",
        "context/compacted",
        "context/compactionFailed",
    }
)


def safe_timings(values):
    """Only first occurrences of known phases, measured from the same admission."""
    if not isinstance(values, dict):
        return {}
    return {
        key: value
        for key, value in values.items()
        if key in TIMINGS and type(value) is int and 0 <= value <= 2147483647
    }


LOCAL = TIMINGS | frozenset(
    {
        "enabled",
        "disabled",
        "connected",
        "connecting",
        "disconnected",
        "stopped",
        "open",
        "close",
        "invalid message",
        "client overloaded",
        "worker/completed",
    }
)
OUTCOMES = frozenset(
    {
        "ok",
        "error",
        "notification",
        "disconnected",
        "completed",
        "interrupted",
        "failed",
        "sent",
        "sendFailed",
    }
)
STAGES = frozenset(
    {
        "active",
        "idle",
        "waitingOnApproval",
        "systemError",
        "reasoning",
        "agentMessage",
        "userMessage",
        "commandExecution",
        "mcpToolCall",
        "dynamicToolCall",
    }
)
REASONS = SAFE | {
    *ModelRequestError.REASONS.values(),
    *FreehandTurnError.MESSAGES,
    "No assistant reply",
    "Worker timed out",
    "Worker execution failed",
    "Turn output limit exceeded",
    "Agent sign-in required",
    "Method not supported by this host",
    "Invalid or out-of-scope request",
    "Initialize first",
    "Host storage unavailable",
    "Session storage unavailable",
    "Gateway request failed",
    "Workspace operation failed",
    "Protected workspace path",
    "Workspace link not allowed",
    "Workspace root changed",
    "Workspace access denied",
    "Workspace is read-only",
    "Path outside the authorized workspace",
    "Workspace path does not exist",
    "File exists (os error 17)",
}


def tool_metrics(source):
    """Validate at capture and on disk read. Never copy native arguments."""
    out = {}
    if source.get("toolAction") in ("read", "search", "listFiles", "other"):
        out["toolAction"] = source["toolAction"]
    if source.get("toolStatus") in ("inProgress", "completed", "failed", "declined"):
        out["toolStatus"] = source["toolStatus"]
    for key, minimum in (("toolMs", 0), ("toolExitCode", -(2**31))):
        value = source.get(key)
        if type(value) is int and minimum <= value < 2**31:
            out[key] = value
    return out


class Event(dict):
    """Requeue delayed completions even if the recent snapshot has rotated."""

    def __init__(self, changed, **fields):
        super().__init__(fields)
        self.changed = changed

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.changed(self)

    def update(self, *args, **kwargs):
        super().update(*args, **kwargs)
        self.changed(self)


class Journal:
    def __init__(self, home, profiles):
        self.path = home / "events.json"
        self.profiles = profiles
        self.rows = deque(maxlen=300)
        self.previous = None
        self.history = History(home)
        self.lock = asyncio.Lock()
        self.pending = OrderedDict()
        self.next_prune = 0
        self.degraded = False
        self.dropped = 0
        self.restore()
        for row in self.rows:
            row.setdefault("eventRef", token_hex(8))
            self.changed(row)

    def changed(self, row):
        # The tuple identity lets the writer acknowledge exactly its snapshot.
        ref = row["eventRef"]
        self.pending[ref] = (row,)
        self.pending.move_to_end(ref)
        if len(self.pending) > 8192:
            self.pending.popitem(last=False)
            self.dropped += 1

    def log(self, key, event):
        stamp = time.time_ns() // 1_000_000
        row = Event(
            self.changed,
            at=stamp // 1000,
            atMs=stamp,
            agent=key,
            event=event,
            eventRef=token_hex(8),
        )
        diagnostics.inherit(row)
        self.rows.append(row)
        self.changed(row)
        return row

    def project(self, row, now, *, retention=86400000):
        # Filter on both sides of the disk boundary. A malformed old file
        # never becomes data served on the management socket.
        if not isinstance(row, dict):
            return None
        stamp, key, event = row.get("atMs"), row.get("agent"), row.get("event")
        if (
            type(stamp) is not int
            or not now - retention <= stamp <= now + 1000
            or not isinstance(key, str)
            or key not in self.profiles
            or not isinstance(event, str)
            or len(event) > 128
        ):
            return None
        if event not in LOCAL and event not in NOTICES:
            event = method_name(event)
        out = dict(at=stamp // 1000, atMs=stamp, agent=key, event=event)
        diagnostics.project_fields(row, out)
        if event in ("item/started", "item/completed") and row.get("stage") in ("commandExecution", "mcpToolCall", "dynamicToolCall"):
            out.update(tool_metrics(row))
        if (
            event == "worker/completed"
            and type(row.get("httpStatus")) is int
            and (
                row["httpStatus"] == 429
                or (
                    isinstance(row.get("reason"), str)
                    and row["reason"] in FreehandTurnError.MESSAGES
                    and 400 <= row["httpStatus"] < 600
                )
            )
        ):
            out["httpStatus"] = row["httpStatus"]
            wait = row.get("retryAfterSec")
            if row["httpStatus"] == 429 and type(wait) is int and 0 < wait <= 86400:
                out["retryAfterSec"] = wait
        if event == "worker/completed" and (
            times := safe_timings(row.get("timingsMs"))
        ):
            out["timingsMs"] = times
        for k in ("code", "durationMs", "chunks"):
            n = row.get(k)
            if type(n) is int and -32768 <= n <= 2147483647:
                out[k] = n
        for k, values in (
            ("outcome", OUTCOMES),
            ("stage", STAGES),
            ("reason", REASONS),
        ):
            v = row.get(k)
            if isinstance(v, str) and v in values:
                out[k] = v
        return out

    def restore(self):
        try:
            st = self.path.lstat()
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
                or st.st_size > 1024 * 1024
            ):
                return
            with os.fdopen(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
                rows = json.loads(f.read(1024 * 1024 + 1))
            if isinstance(rows, list):
                now = time.time_ns() // 1_000_000
                self.rows.extend(
                    r for row in rows[-300:] if (r := self.project(row, now))
                )
        except (OSError, ValueError, RecursionError):
            pass

    async def sync(self):
        async with self.lock:
            now = time.time_ns() // 1_000_000
            self.flush()
            if not self.pending and now < self.next_prune:
                return
            batch = self.pending.copy()
            clean = [
                r
                for (row,) in batch.values()
                if (r := self.project(row, now, retention=RETENTION_MS))
            ]
            try:
                await asyncio.to_thread(self.history.append, clean, now)
            except (OSError, sqlite3.Error, ValueError):
                self.degraded = True
                return
            self.degraded = False
            self.next_prune = now + 60_000
            for ref, record in batch.items():
                if self.pending.get(ref) is record:
                    del self.pending[ref]

    async def query(self, agent=None, limit=300, **filters):
        if type(limit) is not int or not 1 <= limit <= 2000:
            raise ValueError("Invalid log limit")
        await self.sync()
        now = time.time_ns() // 1_000_000
        try:
            rows = await asyncio.to_thread(
                self.history.query, now=now, agent=agent, limit=limit, **filters
            )
        except (OSError, sqlite3.Error, json.JSONDecodeError):
            self.degraded = True
            rows = []
        if self.degraded:
            rows.extend(self.rows)
        matches = {}
        for row in rows:
            item = self.project(row, now, retention=RETENTION_MS)
            if (
                not item
                or not item.get("eventRef")
                or (agent and item["agent"] != agent)
            ):
                continue
            if filters.get("since") is not None and item["atMs"] < filters["since"]:
                continue
            if filters.get("before") is not None and item["atMs"] >= filters["before"]:
                continue
            if all(
                filters.get(k) in (None, item.get(k))
                for k in ("trace", "flow", "selectionRef")
            ):
                matches[item["eventRef"]] = item
        return sorted(matches.values(), key=lambda row: row["atMs"])[-limit:]

    def flush(self):
        now = time.time_ns() // 1_000_000
        while self.rows and self.rows[0]["atMs"] < now - 86400000:
            self.rows.popleft()
        clean = [r for row in self.rows if (r := self.project(row, now))]
        if clean == self.previous:
            return
        tmp = None
        try:
            if self.path.is_symlink():
                return
            with tempfile.NamedTemporaryFile(
                dir=self.path.parent, mode="w", delete=False
            ) as f:
                tmp = f.name
                json.dump(clean, f, separators=(",", ":"))
            os.replace(tmp, self.path)
            self.previous = clean
        except OSError:
            # Diagnostics must not interrupt active requests when storage is full.
            pass
        finally:
            if tmp:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)


class NotificationTrace:
    """Per connection. Coalesce adjacent chunks without retaining their text."""

    def __init__(self, log, key):
        self.log, self.key = log, key
        self.last = None

    def record(self, message, outcome):
        event = message.get("method")
        if not isinstance(event, str) or event not in NOTICES:
            return
        if (
            event.endswith(("/delta", "/outputDelta", "/summaryTextDelta"))
            and self.last
            and self.last["event"] == event
            and self.last.get("outcome") == outcome
            and self.last.get("trace") == (diagnostics.CURRENT.get() or {}).get("trace")
        ):
            self.last["chunks"] = self.last.get("chunks", 1) + 1
            return
        row = self.last = self.log(self.key, event)
        row["outcome"] = outcome
        params = message.get("params", {})
        if not isinstance(params, dict):
            return
        stage = None
        status = params.get("status")
        if isinstance(status, dict):
            flags = status.get("activeFlags")
            stage = (
                "waitingOnApproval"
                if isinstance(flags, list) and "waitingOnApproval" in flags
                else status.get("type")
            )
        if isinstance(params.get("item"), dict):
            stage = params["item"].get("type")
        if isinstance(stage, str) and stage in STAGES:
            row["stage"] = stage
        if event == "thread/tokenUsage/updated" and isinstance(params.get("tokenUsage"), dict):
            usage = params["tokenUsage"]
            last = usage.get("last")
            row["protocol"] = diagnostics.safe_details({
                "contextWindow": usage.get("modelContextWindow"),
                "contextTokens": last.get("totalTokens") if isinstance(last, dict) else None,
            })
        if event == "process/exited":
            row["protocol"] = diagnostics.safe_details({
                "exitOk": params.get("exitCode") == 0,
                "capped": bool(params.get("stdoutCapReached") or params.get("stderrCapReached")),
            })
        if stage == "agentMessage" and event in ("item/started", "item/completed"):
            item = params["item"]
            phase = item.get("phase") or ("pending" if event == "item/started" else "unspecified")
            fields = {"phase": phase}
            if event == "item/completed" and isinstance(item.get("text"), str):
                text = item["text"]
                fields.update(emptyText=not text.strip(), trailingNewline=text.endswith(("\r", "\n")))
            row["protocol"] = diagnostics.safe_details(fields)
        if event in ("turn/started", "turn/completed") and isinstance(params.get("turn"), dict):
            row["protocol"] = diagnostics.safe_details({"turnState": params["turn"].get("status")})
        if stage in ("mcpToolCall", "dynamicToolCall") and event in ("item/started", "item/completed"):
            item = params["item"]
            row.update(tool_metrics(dict(toolStatus=item.get("status"), toolMs=item.get("durationMs"))))
            if item.get("status") == "failed":
                error = item.get("error")
                message = error.get("message") if isinstance(error, dict) else None
                limited = (stage == "mcpToolCall" and isinstance(message, str)
                           and message[:64].lower().startswith("mcp upstream rate limited (http 429)"))
                row["protocol"] = {"toolFailure": "rateLimited" if limited else "failed"}
        if stage == "commandExecution" and event in ("item/started", "item/completed"):
            item = params.get("item", {})
            actions = item.get("commandActions")
            action = actions[0] if isinstance(actions, list) and actions else None
            row.update(tool_metrics(dict(
                toolAction=action.get("type") if isinstance(action, dict) else "other",
                toolStatus=item.get("status"),
                toolMs=item.get("durationMs"),
                toolExitCode=item.get("exitCode"),
            )))
