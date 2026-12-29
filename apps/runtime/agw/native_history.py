"""Read-only projection of public turns from selected local agent histories.

This module intentionally reads a short allowlist of standard, user-level session
locations. It never follows symlinks, emits native identifiers, or returns file
paths and metadata. Conversation text remains subject to the gateway's normal
outbound sensitivity filter.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid
from typing import Any, Iterator


_NAMESPACE = uuid.UUID("8fd03c5a-761e-5f93-b5d6-95cc84007b13")
_ROOTS = {
    "pi": ((".pi", "agent", "sessions"), "jsonl"),
    "grok": ((".grok", "sessions"), "grok"),
    "gemini": ((".gemini", "tmp"), "gemini"),
    "qoder": ((".qoder", "projects"), "qoder"),
    "qwen": ((".qwen", "projects"), "qwen"),
    "antigravity": ((".gemini", "antigravity-cli"), "antigravity"),
    "claude": ((".claude", "projects"), "claude"),
}
_DENIED_COMPONENTS = {
    "subagent", "subagents", "child", "children",
    "team", "teams", "test", "tests", "fixture", "fixtures", "automation",
    "automated", "cron", "internal", "debug",
}
_SAFE_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}$")


def native_thread_id(agent_id: str, native_id: str) -> str:
    """Return the deterministic UUID used to deduplicate an imported native thread."""
    return str(uuid.uuid5(_NAMESPACE, f"{agent_id}\0{native_id}"))


def _home() -> Path:
    value = os.environ.get("HOME")
    return Path(value) if value else Path.home()


def _is_safe_path(path: Path, home: Path) -> bool:
    """Only regular files below the user's home, with no symlink component."""
    try:
        relative = path.relative_to(home)
        current = home
        if home.is_symlink():
            return False
        for part in relative.parts:
            if part in (".", ".."):
                return False
            current = current / part
            if current.is_symlink():
                return False
        return path.is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def _excluded_path(path: Path) -> bool:
    for component in path.parts:
        normalized = re.sub(r"[^a-z0-9]+", "-", component.lower()).strip("-")
        tokens = set(normalized.split("-"))
        if tokens & _DENIED_COMPONENTS:
            return True
    return False


def _paths(agent_id: str, home: Path) -> list[Path]:
    spec = _ROOTS.get(agent_id)
    if spec is None:
        return []
    parts, kind = spec
    root = home.joinpath(*parts)
    if not _safe_directory(root, home):
        return []
    try:
        if kind == "gemini":
            candidates = (p for p in root.glob("*/chats/*") if p.suffix.lower() in (".json", ".jsonl"))
        elif kind == "grok":
            candidates = (
                p for p in root.rglob("*.json")
                if _is_safe_path(p, home) and not _excluded_path(p) and _grok_session_document(p)
            )
        elif kind == "antigravity":
            main_ids = _antigravity_main_ids(home)
            candidates = (
                p for p in root.rglob("transcript_full.jsonl")
                if _is_safe_path(p, home) and not _excluded_path(p)
                and len(set(p.parts) & main_ids) == 1
            )
        elif kind == "claude":
            candidates = root.rglob("*.jsonl")
        elif kind == "qwen":
            candidates = root.glob("*/chats/*.jsonl")
        else:
            candidates = root.rglob("*.jsonl")
        result = []
        for path in candidates:
            if _is_safe_path(path, home) and not _excluded_path(path):
                result.append(path)
        return sorted(result)
    except (OSError, RuntimeError):
        return []


def _safe_directory(path: Path, home: Path) -> bool:
    try:
        relative = path.relative_to(home)
        current = home
        if home.is_symlink() or not home.is_dir():
            return False
        for part in relative.parts:
            if part in (".", ".."):
                return False
            current = current / part
            if current.is_symlink():
                return False
        return path.is_dir()
    except (OSError, ValueError, RuntimeError):
        return False


def _timestamp(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = int(value)
        if number > 100_000_000_000:
            number //= 1000
        return number if 0 < number < 10_000_000_000 else None
    if not isinstance(value, str) or not value or len(value) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _first(obj: dict, *keys: str) -> Any:
    for key in keys:
        value = obj.get(key)
        if value is not None:
            return value
    return None


def _content_text(value: Any) -> str | None:
    """Keep visible text blocks and omit attachments, reasoning and tool blocks."""
    if isinstance(value, str):
        return value if value.strip() else None
    if not isinstance(value, list) or not value:
        return None
    pieces = []
    for block in value:
        if isinstance(block, str):
            text = block
        elif isinstance(block, dict) and (
            block.get("type") in ("text", "input_text", "output_text")
            or ("type" not in block and isinstance(block.get("text"), str))
        ):
            text = block.get("text")
        else:
            continue
        if not isinstance(text, str):
            continue
        pieces.append(text)
    joined = "".join(pieces)
    return joined if joined.strip() else None


def _record_message(record: dict) -> tuple[str | None, str | None, Any, Any, Any]:
    """Normalize common native message envelopes without exposing their metadata."""
    kind = record.get("type")
    message = record.get("message")
    if kind == "message" and isinstance(message, dict):
        role = message.get("role")
        body = _first(message, "content", "text", "parts")
        return role if isinstance(role, str) else None, _content_text(body), _first(message, "model", "modelId", "model_id"), _first(record, "timestamp", "createdAt", "time"), _first(message, "stop_reason", "stopReason", "status")
    # Claude and several SDK transcripts use {type: role, message: {content: ...}}.
    if kind in ("user", "assistant") and isinstance(message, dict):
        return kind, _content_text(_first(message, "content", "text", "parts")), _first(message, "model", "model_id"), _first(record, "timestamp", "createdAt"), _first(message, "stop_reason", "stopReason")
    if kind in ("user", "assistant", "model", "gemini"):
        normalized = "assistant" if kind in ("model", "gemini") else kind
        return normalized, _content_text(_first(record, "text", "content", "parts")), _first(record, "model", "modelId", "model_id"), _first(record, "timestamp", "createdAt", "time"), _first(record, "stop_reason", "stopReason", "status")
    # Gemini exports use {role, content/parts, timestamp} or {type, content}.
    role = record.get("role")
    if role in ("user", "assistant", "model"):
        normalized = "assistant" if role == "model" else role
        return normalized, _content_text(_first(record, "content", "text", "parts")), _first(record, "model", "modelId", "model_id"), _first(record, "timestamp", "createdAt", "time"), _first(record, "stop_reason", "stopReason", "status")
    return None, None, None, None, None


def _records(path: Path, kind: str) -> Iterator[dict]:
    """Stream JSONL rows so long native sessions are never capped or copied whole."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            os.close(fd)
            return
        stream = os.fdopen(fd, "r", encoding="utf-8")
        fd = -1
        try:
            if path.suffix.lower() == ".json":
                parsed = json.load(stream)
                if isinstance(parsed, dict):
                    messages = parsed.get("messages")
                    header = {key: parsed[key] for key in ("sessionId", "session_id", "id", "model") if key in parsed}
                    if isinstance(messages, list):
                        yield header
                        yield from (row for row in messages if isinstance(row, dict))
                    else:
                        yield parsed
                elif isinstance(parsed, list):
                    yield from (row for row in parsed if isinstance(row, dict))
            else:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(row, dict):
                        yield row
        finally:
            stream.close()
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        return
    finally:
        if fd >= 0:
            os.close(fd)


def _grok_session_document(path: Path) -> bool:
    for row in _records(path, "grok"):
        return (
            isinstance(row.get("sessionId"), str)
            and row["sessionId"] == path.parent.name
            and isinstance(row.get("turns"), list)
        )
    return False


def _antigravity_main_ids(home: Path) -> set[str]:
    """Read only identity and parent/depth columns from the local CLI index."""
    index = home / ".gemini" / "antigravity-cli" / "conversation_summaries.db"
    if not _is_safe_path(index, home):
        return set()
    try:
        connection = sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            columns = {row[1] for row in connection.execute('pragma table_info("conversation_summaries")')}
            if not {"conversation_id", "parent_conversation_id", "nesting_depth"}.issubset(columns):
                return set()
            rows = connection.execute(
                "select conversation_id,parent_conversation_id,nesting_depth from conversation_summaries"
            )
            result = set()
            for conversation_id, parent_id, depth in rows:
                if (
                    isinstance(conversation_id, str)
                    and not parent_id
                    and depth in (None, 0)
                ):
                    result.add(conversation_id)
            conversations = index.parent / "conversations"
            if not _safe_directory(conversations, home):
                return set()
            database_ids = {
                p.stem for p in conversations.glob("*.db")
                if _is_safe_path(p, home)
            }
            return result & database_ids
        finally:
            connection.close()
    except (OSError, sqlite3.Error, ValueError):
        return set()


def _truthy_flag(record: dict) -> bool:
    if record.get("parentSessionId") or record.get("parent_session_id"):
        return True
    for key in ("isSubagent", "is_subagent", "isSidechain", "is_sidechain", "isTest", "is_test", "automation", "internal"):
        if record.get(key) is True:
            return True
    return False


_PRIVATE_CHANNELS = {"analysis", "reasoning", "internal", "thought", "hidden", "private"}


def _private_context(value: Any, depth: int = 0) -> bool:
    """Reject assistant records marked as hidden/internal at any nested level."""
    if depth > 8:
        return True
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = str(key).replace("_", "").replace("-", "").lower()
            if normalized in {"hidden", "ishidden", "private", "isprivate", "isinternal", "internal", "isreasoning"} and nested is True:
                return True
            if normalized in {"channel", "phase", "visibility"} and isinstance(nested, str):
                mode = nested.strip().lower()
                if mode in _PRIVATE_CHANNELS:
                    return True
                if normalized == "visibility" and mode not in {"public", "visible", "user", "final"}:
                    return True
            if _private_context(nested, depth + 1):
                return True
    elif isinstance(value, list):
        return any(_private_context(item, depth + 1) for item in value)
    return False


def _safe_model(value: Any) -> str | None:
    if not isinstance(value, str) or not _SAFE_MODEL.fullmatch(value):
        return None
    if ".." in value or "://" in value or value.startswith(("/", "~")):
        return None
    return value


def _session_id(path: Path, kind: str) -> str | None:
    identifiers: set[str] = set()
    for row in _records(path, kind):
        if _truthy_flag(row):
            return None
        value = _first(row, "sessionId", "session_id", "sessionID")
        if value is None and row.get("type") == "session":
            value = row.get("id")
        if isinstance(value, str) and 1 <= len(value) <= 512:
            identifiers.add(value)
            if len(identifiers) > 1:
                return None
    return next(iter(identifiers)) if identifiers else path.stem


def _unsafe_session_id(value: str) -> bool:
    tokens = set(re.sub(r"[^a-z0-9]+", "-", value.lower()).split("-"))
    return bool(tokens & _DENIED_COMPONENTS)


def _status(value: Any) -> str:
    if value is True:
        return "failed"
    if isinstance(value, str):
        normalized = value.lower()
        if any(token in normalized for token in ("interrupt", "abort", "cancel")):
            return "interrupted"
        if any(token in normalized for token in ("error", "fail")):
            return "failed"
    return "completed"


def _project_file(agent_id: str, path: Path, kind: str) -> Iterator[dict]:
    if agent_id == "grok":
        yield from _project_grok_session(path)
        return
    if agent_id == "antigravity":
        yield from _project_antigravity_transcript(path)
        return
    native_id = _session_id(path, kind)
    if native_id is None:
        return
    if _unsafe_session_id(native_id):
        return
    thread_id = native_thread_id(agent_id, native_id)
    pending: dict | None = None

    def projected(turn: dict) -> dict:
        end = turn.get("completedAt") or turn["startedAt"]
        return {
            "agentId": agent_id,
            "threadId": thread_id,
            "turnId": str(uuid.uuid5(_NAMESPACE, f"{agent_id}\0{native_id}\0{turn['ordinal']}\0{turn['startedAt']}")),
            "startedAt": turn["startedAt"],
            "completedAt": end,
            "status": turn.get("status", "completed"),
            "model": turn.get("model"),
            "userText": turn["user"],
            "assistantText": "\n\n".join(turn["assistant"]),
        }

    ordinal = 0
    for row in _records(path, kind):
        # Session/header records may identify an explicitly unsafe transcript.
        if row.get("type") in ("system", "developer", "summary", "internal"):
            continue
        role, text, model, raw_time, raw_status = _record_message(row)
        if role == "user":
            if pending and pending.get("assistant"):
                yield projected(pending)
            ordinal += 1
            if agent_id == "grok" and any(key in row for key in ("synthetic_reason", "prompt_index")):
                pending = None
                continue
            started = _timestamp(raw_time)
            pending = None if started is None or text is None else {
                "ordinal": ordinal, "startedAt": started, "user": text,
                "assistant": [], "blocked": False, "status": "completed",
                "model": None, "completedAt": None,
            }
        elif role == "assistant" and pending is not None:
            if _private_context(row):
                continue
            # An assistant entry with attachment, tool call or reasoning blocks is omitted.
            if text is None:
                continue
            pending["assistant"].append(text)
            pending["completedAt"] = _timestamp(raw_time) or pending["completedAt"]
            pending["status"] = _status(raw_status if raw_status is not None else row.get("error"))
            pending["model"] = pending["model"] or _safe_model(model)
        elif role in ("tool", "function", "system", "developer") and pending is not None:
            continue
    if pending and pending.get("assistant"):
        yield projected(pending)


def _grok_transcript_stats(path: Path) -> tuple[int, int, bool]:
    public_users = 0
    assistants = 0
    unsafe = False
    for row in _records(path, "jsonl"):
        unsafe = unsafe or _truthy_flag(row)
        if row.get("type") == "user" and not any(key in row for key in ("synthetic_reason", "prompt_index")):
            if not _private_context(row) and _content_text(_first(row, "content", "text", "parts")):
                public_users += 1
        elif row.get("type") == "assistant":
            assistants += 1
    return public_users, assistants, unsafe


def _grok_transcript(meta_path: Path, expected_turns: int) -> Path | None:
    candidates = []
    try:
        for path in meta_path.parent.glob("*.jsonl"):
            if not _is_safe_path(path, _home()) or _excluded_path(path):
                continue
            users, assistants, unsafe = _grok_transcript_stats(path)
            if users and assistants and not unsafe and users == expected_turns:
                candidates.append(path)
    except (OSError, RuntimeError):
        return None
    return candidates[0] if len(candidates) == 1 else None


def _project_grok_session(meta_path: Path) -> Iterator[dict]:
    metadata = next(_records(meta_path, "grok"), None)
    if not isinstance(metadata, dict):
        return
    native_id = metadata.get("sessionId")
    turns = metadata.get("turns")
    if not isinstance(native_id, str) or native_id != meta_path.parent.name or not isinstance(turns, list) or _unsafe_session_id(native_id):
        return
    end_times = []
    statuses = []
    models = []
    for turn in turns:
        if not isinstance(turn, dict):
            return
        ended = _timestamp(turn.get("endedAt"))
        if ended is None:
            return
        end_times.append(ended)
        statuses.append(_status(turn.get("status")))
        models.append(_safe_model(turn.get("primaryModelId")))
    if not end_times:
        return
    transcript = _grok_transcript(meta_path, len(end_times))
    if transcript is None:
        return

    thread_id = native_thread_id("grok", native_id)
    pending = None
    turn_index = 0
    previous_end = end_times[0]
    for row in _records(transcript, "jsonl"):
        kind = row.get("type")
        if kind == "user":
            if pending and pending["assistant"]:
                yield {
                    "agentId": "grok", "threadId": thread_id,
                    "turnId": str(uuid.uuid5(_NAMESPACE, f"grok\0{native_id}\0{pending['ordinal']}\0{pending['startedAt']}")),
                    "startedAt": pending["startedAt"], "completedAt": pending["completedAt"],
                    "status": pending["status"], "model": pending["model"],
                    "userText": pending["user"], "assistantText": "\n\n".join(pending["assistant"]),
                }
                pending = None
            if any(key in row for key in ("synthetic_reason", "prompt_index")) or _private_context(row):
                continue
            user_text = _content_text(_first(row, "content", "text", "parts"))
            if not user_text or turn_index >= len(end_times):
                continue
            ended = end_times[turn_index]
            started = previous_end if turn_index else ended
            turn_index += 1
            previous_end = ended
            pending = {
                "ordinal": turn_index, "startedAt": started, "completedAt": ended,
                "status": statuses[turn_index - 1], "model": models[turn_index - 1],
                "user": user_text, "assistant": [],
            }
        elif kind == "assistant" and pending and not _private_context(row):
            text = _content_text(_first(row, "content", "text", "parts"))
            if text:
                pending["assistant"].append(text)
                pending["model"] = pending["model"] or _safe_model(_first(row, "model", "modelId", "model_id"))
    if pending and pending["assistant"]:
        yield {
            "agentId": "grok", "threadId": thread_id,
            "turnId": str(uuid.uuid5(_NAMESPACE, f"grok\0{native_id}\0{pending['ordinal']}\0{pending['startedAt']}")),
            "startedAt": pending["startedAt"], "completedAt": pending["completedAt"],
            "status": pending["status"], "model": pending["model"],
            "userText": pending["user"], "assistantText": "\n\n".join(pending["assistant"]),
        }


def _project_antigravity_transcript(path: Path) -> Iterator[dict]:
    ids = set(path.parts) & _antigravity_main_ids(_home())
    if len(ids) != 1:
        return
    native_id = next(iter(ids))
    thread_id = native_thread_id("antigravity", native_id)
    pending = None
    ordinal = 0

    def projected(turn: dict) -> dict:
        return {
            "agentId": "antigravity", "threadId": thread_id,
            "turnId": str(uuid.uuid5(_NAMESPACE, f"antigravity\0{native_id}\0{turn['ordinal']}\0{turn['startedAt']}")),
            "startedAt": turn["startedAt"], "completedAt": turn["completedAt"],
            "status": turn["status"], "model": turn["model"],
            "userText": turn["user"], "assistantText": "\n\n".join(turn["assistant"]),
        }

    for row in _records(path, "antigravity"):
        kind = row.get("type")
        if kind == "USER_INPUT":
            if pending and pending["assistant"]:
                yield projected(pending)
            pending = None
            if _private_context(row):
                continue
            text = _content_text(row.get("content"))
            started = _timestamp(row.get("created_at"))
            if not text or started is None:
                continue
            ordinal += 1
            pending = {
                "ordinal": ordinal, "startedAt": started, "completedAt": started,
                "status": _status(row.get("status")), "model": None,
                "user": text, "assistant": [],
            }
        elif kind == "PLANNER_RESPONSE" and pending and not _private_context(row):
            text = _content_text(row.get("content"))
            if not text:
                continue
            pending["assistant"].append(text)
            pending["completedAt"] = _timestamp(row.get("created_at")) or pending["completedAt"]
            pending["status"] = _status(row.get("status"))
            pending["model"] = pending["model"] or _safe_model(row.get("model"))
    if pending and pending["assistant"]:
        yield projected(pending)


def iter_native_turns(agent_ids) -> Iterator[dict]:
    """Yield public user/assistant turns for known, enabled native profile IDs.

    ``agent_ids`` must come from the gateway's configured profile list. The
    function applies a second allowlist and never discovers unrelated Codex data.
    """
    home = _home()
    if home.is_symlink() or not home.is_dir():
        return
    seen: set[str] = set()
    seen_turns: set[str] = set()
    for agent_id in agent_ids or ():
        if not isinstance(agent_id, str) or agent_id not in _ROOTS or agent_id in seen:
            continue
        seen.add(agent_id)
        kind = _ROOTS[agent_id][1]
        for path in _paths(agent_id, home):
            for turn in _project_file(agent_id, path, kind):
                if turn["turnId"] not in seen_turns:
                    seen_turns.add(turn["turnId"])
                    yield turn


def native_history_summary(agent_ids) -> dict:
    """Return aggregate dry-run counts without conversation text or path data."""
    requested = list(agent_ids or ())
    unique = {agent_id for agent_id in requested if isinstance(agent_id, str)}
    supported = sorted(agent_id for agent_id in unique if agent_id in _ROOTS)
    unsupported = sorted(agent_id for agent_id in unique if agent_id not in _ROOTS)
    home = _home()
    excluded = {
        "unsupported_agent": sum(1 for agent_id in requested if not isinstance(agent_id, str) or agent_id not in _ROOTS),
        "no_safe_standard_history_directory": sum(
            1 for agent_id in supported
            if not _safe_directory(home.joinpath(*_ROOTS[agent_id][0]), home)
        ),
    }
    thread_ids: set[str] = set()
    turn_count = 0
    turns_by_agent = {agent_id: 0 for agent_id in supported}
    threads_by_agent = {agent_id: set() for agent_id in supported}
    statuses_by_agent: dict[str, dict[str, int]] = {agent_id: {} for agent_id in supported}
    for turn in iter_native_turns(supported):
        turn_count += 1
        thread_ids.add(turn["threadId"])
        turns_by_agent[turn["agentId"]] += 1
        threads_by_agent[turn["agentId"]].add(turn["threadId"])
        status_counts = statuses_by_agent[turn["agentId"]]
        status_counts[turn["status"]] = status_counts.get(turn["status"], 0) + 1
    no_public_agents = sorted(
        agent_id for agent_id, count in turns_by_agent.items()
        if count == 0 and _safe_directory(home.joinpath(*_ROOTS[agent_id][0]), home)
    )
    if no_public_agents:
        excluded["no_public_complete_turns"] = len(no_public_agents)
    return {
        "supportedAgents": supported,
        "excludedProfiles": {
            "unsupportedAgentIds": unsupported,
            "noPublicCompleteTurnAgentIds": no_public_agents,
        },
        "turnsByAgent": turns_by_agent,
        "threadsByAgent": {agent_id: len(ids) for agent_id, ids in threads_by_agent.items()},
        "candidateFilesByAgent": {agent_id: len(_paths(agent_id, home)) for agent_id in supported},
        "statusesByAgent": statuses_by_agent,
        "inferredStartedAtByAgent": {"grok": turns_by_agent["grok"]} if turns_by_agent.get("grok") else {},
        "turnCount": turn_count,
        "threadCount": len(thread_ids),
        "excluded": excluded,
        "limitations": [
            "Only allowlisted standard local session formats are projected.",
            "Unsupported configured profiles have no verified safe native transcript reader.",
            "Symlinked, test, automation, internal and child-agent paths are excluded.",
            "Native IDs and metadata are not returned; use stable projected thread IDs for import idempotency and reconcile existing gateway-native mappings before creating threads.",
            "Conversation text requires the gateway outbound sensitivity filter before transmission.",
        ],
    }
