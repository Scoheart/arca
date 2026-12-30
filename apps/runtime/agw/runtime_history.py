"""Explicit, read-only planning for Agent Gateway cloud history import."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid
from urllib.parse import quote

import aiohttp

from .api_paths import HISTORY_PATH
from .native_history import iter_native_turns, native_thread_id
from .runtime import MAX_BODY, safe_text, validate_endpoint
from .session_archive import sensitive_text

MAX_TURNS = 100
MAX_RESPONSE_BYTES = 1_048_576
BEANCOUNT = re.compile(
    r"(?im)^(?:\d{4}-\d{2}-\d{2}\s+(?:open|close|commodity|balance|pad|price|note|document|event|custom|query)\b"
    r"|\s{2,}(?:Assets|Liabilities|Equity|Income|Expenses):[A-Za-z0-9:_-]+(?:\s+-?[0-9][0-9,.]*(?:\s+[A-Z][A-Z0-9_-]*)?)?)"
)
UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
ACCOUNT = re.compile(r"^[a-f0-9]{20}$")
AGENT = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")


def _canonical_id(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except (ValueError, TypeError, AttributeError):
        return False


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value > 100_000_000_000:
        value = value / 1000
    if value <= 0 or value >= 10_000_000_000:
        return None
    return int(value)


def _sanitize_field(value):
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, "invalid"
    if sensitive_text(value) or safe_text(value, limit=len(value)) != value:
        return "[已隐藏敏感内容]", "credential"
    if BEANCOUNT.search(value):
        return "[已隐藏敏感内容]", "beancount"
    return value, None


def _text_fingerprint(turn):
    text = "\0".join((turn.get("userText") or "", turn.get("assistantText") or ""))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _turn_fingerprint(turn):
    return turn.get("threadId"), _text_fingerprint(turn)


def _safe_path(path, base, *, directory=False):
    try:
        base = Path(base).absolute()
        path = Path(path).absolute()
        if not path.is_relative_to(base):
            return False
        current = base
        if current.is_symlink() or not current.is_dir():
            return False
        for part in path.relative_to(base).parts:
            current = current / part
            if current.is_symlink():
                return False
            if current != path:
                component = current.lstat()
                if not stat.S_ISDIR(component.st_mode) or component.st_uid != os.getuid():
                    return False
        st = path.lstat()
        if st.st_uid != os.getuid():
            return False
        if directory:
            return stat.S_ISDIR(st.st_mode)
        return stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    except (OSError, ValueError, RuntimeError):
        return False


def _gateway_thread_safe(meta):
    if not isinstance(meta, dict):
        return False
    for key in ("parentThreadId", "parent_thread_id", "forkedFromId", "forked_from_id"):
        if meta.get(key):
            return False
    for key in ("isSubagent", "is_subagent", "isSidechain", "is_sidechain", "isTest", "is_test", "automation", "internal"):
        if meta.get(key) is True:
            return False
    for key in ("originator", "threadSource", "source"):
        value = meta.get(key)
        if isinstance(value, str) and re.search(
            r"(?i)(?:subagent|child|automation|automated|\btest\b|fixture|internal|cron)", value
        ):
            return False
    return True


def _gateway_turn(item, thread_id):
    if not isinstance(item, dict) or not _canonical_id(item.get("id")):
        return None, "invalid"
    status = item.get("status")
    if status not in {"completed", "interrupted", "failed"}:
        return None, "invalid"
    started = _seconds(item.get("startedAt"))
    completed = _seconds(item.get("completedAt"))
    if started is None or completed is None or completed < started:
        return None, "invalid"
    from .runtime import public_user_text

    user = "\n".join(
        public_user_text(value)
        for value in item.get("items", [])
        if isinstance(value, dict) and value.get("type") == "userMessage"
    )
    answer = "\n".join(
        value["text"]
        for value in item.get("items", [])
        if isinstance(value, dict)
        and value.get("type") == "agentMessage"
        and value.get("phase") in (None, "final_answer", "finalAnswer")
        and isinstance(value.get("text"), str)
    )
    if not user and not answer:
        return None, "invalid"
    user, user_reason = _sanitize_field(user)
    answer, answer_reason = _sanitize_field(answer)
    reasons = [reason for reason in (user_reason, answer_reason) if reason]
    model = item.get("model")
    if not isinstance(model, str) or not model or len(model) > 128:
        model = None
    else:
        model, model_reason = _sanitize_field(model)
        if model_reason:
            reasons.append("credential" if model_reason == "credential" else model_reason)
    return {
        "turnId": item["id"],
        "status": status,
        "startedAt": started,
        "completedAt": completed,
        "userText": user or None,
        "assistantText": answer or None,
        "model": model,
        "threadId": thread_id,
    }, reasons


def _gateway_turns(home, account, agent_ids):
    result = defaultdict(list)
    mapped_native = defaultdict(list)
    counts = defaultdict(Counter)
    excluded = defaultdict(Counter)
    thread_counts = Counter()
    root = Path(home).absolute()
    sessions = root / "sessions"
    if not _safe_path(sessions, root, directory=True):
        return result, mapped_native, counts, excluded, thread_counts
    for agent_id in agent_ids:
        if not AGENT.fullmatch(agent_id) or agent_id.startswith("echo"):
            excluded[agent_id]["unsupportedAgent"] += 1
            continue
        db = sessions / account / agent_id / "index.sqlite"
        if not _safe_path(db, sessions):
            continue
        try:
            if db.stat().st_size > 256 * 1024 * 1024:
                excluded[agent_id]["sourceReadFailures"] += 1
                continue
            if any(
                (db.with_name(db.name + suffix).exists() and not _safe_path(db.with_name(db.name + suffix), sessions))
                for suffix in ("-wal", "-shm")
            ):
                excluded[agent_id]["sourceReadFailures"] += 1
                continue
            uri = "file:" + quote(str(db), safe="/:@") + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=2)
            try:
                threads = connection.execute(
                    "SELECT id,meta,native,archived FROM threads ORDER BY rowid"
                ).fetchall()
                for local_id, raw_meta, native_id, _archived in threads:
                    if not _canonical_id(local_id):
                        excluded[agent_id]["invalidTurns"] += 1
                        continue
                    try:
                        meta = json.loads(raw_meta)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        excluded[agent_id]["invalidTurns"] += 1
                        continue
                    if not _gateway_thread_safe(meta):
                        excluded[agent_id]["excludedThreads"] += 1
                        continue
                    thread_counts[agent_id] += 1
                    if isinstance(native_id, str) and native_id:
                        mapped = native_thread_id(agent_id, native_id)
                        mapped_native[agent_id].append((mapped, local_id))
                    seen_turns = set()
                    for (raw_turn,) in connection.execute(
                        "SELECT body FROM turns WHERE thread=? ORDER BY rowid", (local_id,)
                    ):
                        try:
                            item = json.loads(raw_turn)
                        except (TypeError, ValueError, json.JSONDecodeError):
                            excluded[agent_id]["invalidTurns"] += 1
                            continue
                        projected, why = _gateway_turn(item, local_id)
                        if isinstance(why, str):
                            excluded[agent_id]["invalidTurns"] += 1
                            continue
                        turn_key = projected["turnId"]
                        if turn_key in seen_turns:
                            excluded[agent_id]["sourceDuplicates"] += 1
                            continue
                        seen_turns.add(turn_key)
                        excluded[agent_id]["filteredCredentialFields"] += sum(
                            reason == "credential" for reason in why
                        )
                        excluded[agent_id]["filteredBeancountFields"] += sum(
                            reason == "beancount" for reason in why
                        )
                        excluded[agent_id]["invalidFields"] += sum(
                            reason == "invalid" for reason in why
                        )
                        result[agent_id].append(projected)
                        counts[agent_id][_turn_fingerprint(projected)] += 1
            finally:
                connection.close()
        except (OSError, sqlite3.Error, ValueError):
            excluded[agent_id]["sourceReadFailures"] += 1
    return result, mapped_native, counts, excluded, thread_counts


def build_batches(agent_id, turns, limit=MAX_BODY):
    """Return bounded, same-thread v1 batches and count indivisible oversize turns."""
    grouped = defaultdict(list)
    for item in sorted(turns, key=lambda row: (row["threadId"], row["startedAt"], row["turnId"])):
        grouped[item["threadId"]].append(item)
    batches = []
    oversized = 0
    for thread_id, rows in grouped.items():
        current = []
        for turn in rows:
            wire_turn = {
                key: turn[key]
                for key in ("turnId", "status", "startedAt", "completedAt", "userText", "assistantText", "model")
                if turn.get(key) is not None
            }
            candidate = {
                "version": 1,
                "agentId": agent_id,
                "threadId": thread_id,
                "turns": [*current, wire_turn],
            }
            encoded = json.dumps(candidate, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > limit or len(current) >= MAX_TURNS:
                if current:
                    batches.append({
                        "version": 1,
                        "agentId": agent_id,
                        "threadId": thread_id,
                        "turns": current,
                    })
                    current = []
                    candidate["turns"] = [wire_turn]
                    encoded = json.dumps(candidate, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if len(encoded) > limit:
                    oversized += 1
                    continue
            current.append(wire_turn)
        if current:
            batches.append({
                "version": 1,
                "agentId": agent_id,
                "threadId": thread_id,
                "turns": current,
            })
    return batches, oversized


class RuntimeHistoryClient:
    def __init__(self, binding, *, timeout=32):
        self.endpoint = validate_endpoint(binding.get("endpoint")) + HISTORY_PATH
        self.token = binding.get("token")
        self.timeout = timeout

    async def post(self, body):
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_BODY:
            raise ValueError("History batch exceeds body limit")
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    self.endpoint,
                    data=encoded,
                    headers={
                        "Authorization": "Bearer " + self.token,
                        "Content-Type": "application/json",
                    },
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        if response.status in {408, 425, 429} or response.status >= 500:
                            raise HistoryTransientError("History sync unavailable")
                        raise RuntimeError("History request rejected")
                    raw = await response.content.read(MAX_RESPONSE_BYTES + 1)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise RuntimeError("Invalid history response")
                    value = json.loads(raw)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, json.JSONDecodeError):
            raise HistoryTransientError("History sync unavailable") from None
        if not isinstance(value, dict):
            raise RuntimeError("Invalid history response")
        result = {}
        for key in ("accepted", "alreadyPresent", "conflicts"):
            number = value.get(key)
            if type(number) is not int or number < 0:
                raise RuntimeError("Invalid history response")
            result[key] = number
        return result


class HistoryTransientError(RuntimeError):
    """An idempotent history batch may be retried after a transient failure."""


class RuntimeHistory:
    def __init__(
        self, home, binding, *, agent_ids=None, configured_agents=None, native_iter=None
    ):
        self.home = Path(home).absolute()
        self.binding = dict(binding) if isinstance(binding, dict) else binding
        self.agent_ids = agent_ids
        self.configured_agents = (
            set(configured_agents) if configured_agents is not None else None
        )
        self.native_iter = native_iter or iter_native_turns

    def _agents(self):
        binding = self.binding
        if (
            not isinstance(binding, dict)
            or binding.get("enabled") is not True
            or binding.get("shareContent") is not True
        ):
            raise ValueError("Runtime must be enabled and content sharing enabled")
        validate_endpoint(binding.get("endpoint"))
        if not all(isinstance(binding.get(key), str) and binding.get(key) for key in ("token", "deviceId")):
            raise ValueError("Runtime binding unavailable")
        account = binding.get("hostAccountScope")
        if not isinstance(account, str) or not ACCOUNT.fullmatch(account):
            raise ValueError("Trusted local Host account unavailable")
        anchor_agent = binding.get("hostAccountAgentId")
        allowed = binding.get("allowedAgents")
        if not isinstance(allowed, list) or not all(isinstance(agent, str) and AGENT.fullmatch(agent) for agent in allowed):
            raise ValueError("Invalid runtime agent allowlist")
        if not isinstance(anchor_agent, str) or anchor_agent not in allowed:
            raise ValueError("Trusted local Host account unavailable")
        chosen = list(dict.fromkeys(self.agent_ids if self.agent_ids is not None else allowed))
        if any(agent not in allowed or agent.startswith("echo") for agent in chosen):
            raise ValueError("History agent is outside the local allowlist")
        if self.configured_agents is not None and any(
            agent not in self.configured_agents for agent in chosen
        ):
            raise ValueError("History agent is not configured locally")
        return account, chosen

    def _plan(self):
        account, agents = self._agents()
        gateway, native_maps, gateway_fingerprints, excluded, gateway_threads = _gateway_turns(
            self.home, account, agents
        )
        stats = {
            agent: {
                "gatewayTurns": len(gateway.get(agent, [])),
                "gatewayThreads": gateway_threads[agent],
                "nativeTurns": 0,
                "nativeThreads": 0,
                "overlapTurns": 0,
                "additionalNativeTurns": 0,
                "filteredCredentialFields": excluded[agent]["filteredCredentialFields"],
                "filteredBeancountFields": excluded[agent]["filteredBeancountFields"],
                "invalidFields": excluded[agent]["invalidFields"],
                "invalidTurns": excluded[agent]["invalidTurns"],
                "excludedThreads": excluded[agent]["excludedThreads"],
                "sourceReadFailures": excluded[agent]["sourceReadFailures"],
                "sourceDuplicates": 0,
            }
            for agent in agents
        }
        native = defaultdict(list)
        seen_native = set()
        native_thread_ids = defaultdict(set)
        source_failures = 0
        try:
            for row in self.native_iter(agents):
                if not isinstance(row, dict) or row.get("agentId") not in stats:
                    source_failures += 1
                    continue
                agent = row["agentId"]
                stats[agent]["nativeTurns"] += 1
                if isinstance(row.get("threadId"), str):
                    native_thread_ids[agent].add(row["threadId"])
                thread = row.get("threadId")
                for mapped, local_thread in native_maps.get(agent, []):
                    if mapped == thread:
                        thread = local_thread
                        break
                item = dict(row, threadId=thread)
                if (
                    not _canonical_id(item.get("threadId"))
                    or not _canonical_id(item.get("turnId"))
                    or item.get("status") not in {"completed", "interrupted", "failed"}
                    or _seconds(item.get("startedAt")) is None
                    or _seconds(item.get("completedAt")) is None
                ):
                    stats[agent]["invalidTurns"] += 1
                    continue
                item["startedAt"] = _seconds(item["startedAt"])
                item["completedAt"] = _seconds(item["completedAt"])
                if item["completedAt"] < item["startedAt"]:
                    stats[agent]["invalidTurns"] += 1
                    continue
                user = item.get("userText")
                answer = item.get("assistantText")
                if (user is not None and not isinstance(user, str)) or (
                    answer is not None and not isinstance(answer, str)
                ):
                    stats[agent]["invalidTurns"] += 1
                    continue
                user, user_reason = _sanitize_field(user)
                answer, answer_reason = _sanitize_field(answer)
                reasons = [reason for reason in (user_reason, answer_reason) if reason]
                if user is None and answer is None:
                    stats[agent]["invalidTurns"] += 1
                    continue
                stats[agent]["filteredCredentialFields"] += sum(
                    reason == "credential" for reason in reasons
                )
                stats[agent]["filteredBeancountFields"] += sum(
                    reason == "beancount" for reason in reasons
                )
                stats[agent]["invalidFields"] += sum(
                    reason == "invalid" for reason in reasons
                )
                item["userText"] = user or None
                item["assistantText"] = answer or None
                model = item.get("model")
                if isinstance(model, str) and model and len(model) <= 128:
                    model, model_reason = _sanitize_field(model)
                    if model_reason:
                        stats[agent]["filteredCredentialFields"] += 1
                else:
                    model = None
                item["model"] = model
                native_key = (agent, item["threadId"], item["turnId"])
                if native_key in seen_native:
                    stats[agent]["sourceDuplicates"] += 1
                    continue
                seen_native.add(native_key)
                native[agent].append(item)
        except (OSError, ValueError, RuntimeError, TypeError):
            source_failures += 1

        for agent in agents:
            stats[agent]["nativeThreads"] = len(native_thread_ids[agent])

        selected = defaultdict(list)
        for agent in agents:
            for item in gateway.get(agent, []):
                selected[agent].append(item)
            fingerprints = gateway_fingerprints[agent].copy()
            for item in native.get(agent, []):
                fingerprint = _turn_fingerprint(item)
                if fingerprints[fingerprint] > 0:
                    fingerprints[fingerprint] -= 1
                    stats[agent]["overlapTurns"] += 1
                    continue
                stats[agent]["additionalNativeTurns"] += 1
                selected[agent].append(item)

        batches = []
        oversized = 0
        for agent in agents:
            by_agent, skipped = build_batches(agent, selected.get(agent, []))
            batches.extend(by_agent)
            oversized += skipped
            stats[agent]["oversizedTurns"] = skipped
        for agent in agents:
            agent_batches = [batch for batch in batches if batch["agentId"] == agent]
            stats[agent]["eligibleTurns"] = sum(
                len(batch["turns"]) for batch in agent_batches
            )
            stats[agent]["eligibleThreads"] = len(
                {batch["threadId"] for batch in agent_batches}
            )
        summary = {
            "agents": stats,
            "eligibleTurns": sum(len(batch["turns"]) for batch in batches),
            "eligibleThreads": len({batch["threadId"] for batch in batches}),
            "batchCount": len(batches),
            "oversizedTurns": oversized,
            "sourceFailures": source_failures,
            "uploaded": False,
        }
        return batches, summary

    def dry_run(self):
        return self._plan()[1]

    async def upload(self, *, consent=False, client=None):
        if consent is not True:
            raise PermissionError("Explicit history upload consent required")
        batches, summary = self._plan()
        sender = client or RuntimeHistoryClient(self.binding)
        totals = Counter()
        for body in batches:
            for attempt in range(3):
                try:
                    result = await sender.post(body)
                    break
                except HistoryTransientError:
                    if attempt == 2:
                        raise RuntimeError("History sync unavailable") from None
                    await asyncio.sleep(0.2 * (2**attempt))
            if not isinstance(result, dict) or any(
                type(result.get(key)) is not int or result[key] < 0
                for key in ("accepted", "alreadyPresent", "conflicts")
            ) or sum(result[key] for key in ("accepted", "alreadyPresent", "conflicts")) != len(body["turns"]):
                raise RuntimeError("Invalid history response")
            for key in ("accepted", "alreadyPresent", "conflicts"):
                totals[key] += result[key]
        return {
            **summary,
            "uploaded": True,
            "accepted": totals["accepted"],
            "alreadyPresent": totals["alreadyPresent"],
            "conflicts": totals["conflicts"],
        }
