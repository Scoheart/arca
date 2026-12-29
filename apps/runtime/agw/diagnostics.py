"""Content-free correlation. Never copy incoming IDs, model names or edit paths."""

import re
from contextvars import ContextVar
from hashlib import blake2s
from pathlib import PurePosixPath
from secrets import token_hex

from .catalog import LEVELS

CURRENT = ContextVar("gateway_diagnostic", default=None)
REF = re.compile(r"[0-9a-f]{16}")
LINKS = ("trace", "flow", "selectionRef", "modelRef", "nativeRef")
WORKSPACES = (
    "project",
    "readonlyProject",
    "homeAlias",
    "projectAlias",
    "outside",
)
DIRECTORY_MODES = ("recursive", "exclusive", "unique")
PICKER_FLAGS = frozenset(
    {
        "model",
        "effort",
        "providerEcho",
        "providerReset",
        "providerDefault",
        "providerOther",
        "tierReset",
        "tierOther",
        "profile",
        "profileScoped",
        "modelOption",
        "executionPolicy",
        "policyIgnored",
        "desktopToolsIgnored",
        "baseInstructionsIgnored",
        "other",
        "duplicate",
        "malformed",
        "levelReset",
        "changed",
        "unchanged",
    }
)
THREAD_LIST_FILTERS = frozenset(
    {
        "archived",
        "cursor",
        "cwd",
        "parentThreadId",
        "ancestorThreadId",
        "attachedToThreadId",
        "excludedThreadIds",
        "includedThreadIds",
        "modelProviders",
        "projectId",
        "sectionId",
        "searchTerm",
        "sortDirection",
        "sortKey",
        "sourceKinds",
    }
)


def thread_list(candidates, matched, returned, params):
    row = CURRENT.get()
    if row is not None:
        row["threadList"] = {
            "candidates": candidates,
            "matched": matched,
            "returned": returned,
            "filters": sorted(THREAD_LIST_FILTERS.intersection(params)),
        }


def ref(domain, value):
    return blake2s((domain + "\0" + value).encode(), digest_size=8).hexdigest()


def begin(row, queue_ms):
    row.update(trace=token_hex(8), queueMs=queue_ms)
    return CURRENT.set(row)


def inherit(row):
    parent = CURRENT.get()
    if parent is not None:
        for key in (*LINKS, "effort"):
            if key in parent:
                row[key] = parent[key]


def flag(value):
    row = CURRENT.get()
    if row is not None and value in PICKER_FLAGS:
        flags = row.setdefault("picker", [])
        if value not in flags:
            flags.append(value)


def workspace(kind, mode=None):
    row = CURRENT.get()
    if row is not None:
        if kind in WORKSPACES:
            row["workspace"] = kind
        if mode in DIRECTORY_MODES:
            row["directoryMode"] = mode


def mark_model(profile, version, meta=None, *, default_effort=None):
    row = CURRENT.get()
    if row is None:
        return
    if meta:
        row["flow"] = ref("thread", meta["id"])
    try:
        item = profile.choice(meta["model"] if meta else None)
        level = meta.get("_effort") if meta else default_effort
        if level not in item.efforts:
            level = item.default_effort
        native, _ = item.route(level)
    except (ValueError, KeyError, TypeError):
        return
    row["modelRef"] = ref("model", item.id)
    row["nativeRef"] = ref("native", native)
    row["effort"] = level or "none"
    if isinstance(version, str) and version and item.id == profile.default:
        row["selectionRef"] = ref("selection", version)
    else:
        row.pop("selectionRef", None)


def project_fields(row, out):
    if details := safe_details(row.get("protocol")):
        out["protocol"] = details
    listing = row.get("threadList")
    if isinstance(listing, dict):
        counts = [listing.get(k) for k in ("candidates", "matched", "returned")]
        flags = listing.get("filters")
        if (
            all(type(n) is int and 0 <= n <= 2147483647 for n in counts)
            and counts[0] >= counts[1] >= counts[2]
            and isinstance(flags, list)
            and all(isinstance(f, str) and f in THREAD_LIST_FILTERS for f in flags)
        ):
            out["threadList"] = dict(
                zip(("candidates", "matched", "returned"), counts),
                filters=sorted(set(flags)),
            )
    if row.get("workspace") in WORKSPACES:
        out["workspace"] = row["workspace"]
    if row.get("directoryMode") in DIRECTORY_MODES:
        out["directoryMode"] = row["directoryMode"]
    for key in ("eventRef", *LINKS):
        value = row.get(key)
        if isinstance(value, str) and REF.fullmatch(value):
            out[key] = value
    if row.get("effort") in LEVELS:
        out["effort"] = row["effort"]
    if row.get("delivery") in ("sent", "sendFailed"):
        out["delivery"] = row["delivery"]
    if isinstance(row.get("picker"), list):
        flags = sorted(
            {x for x in row["picker"] if isinstance(x, str) and x in PICKER_FLAGS}
        )
        if flags:
            out["picker"] = flags
    for key in ("queueMs", "replyMs", "discoveryMs", "persistMs"):
        value = row.get(key)
        if type(value) is int and 0 <= value <= 2147483647:
            out[key] = value


# Strict allowlist on both recording and readback. No commands, paths, MCP
# arguments, messages, raw cursors, environment values or provider replies.
DETAIL_ENUMS = {
    "probe": ("compression", "prewarm", "mcpEvents", "sessions", "images", "discover", "sample", "auth", "remoteControl"),
    "toolFailure": ("rateLimited", "failed"),
    "clientKind": ("desktop", "mobile", "other"),
    "threadKey": ("uuid4", "uuid7", "other"),
    "pathKind": ("git", "instructions", "workspace", "config", "manifest", "other"),
    "missingPart": ("leaf", "parent"),
    "lookup": ("absent", "expiredTemporary", "differentConnection"),
    "gitProbe": ("location", "worktrees", "status", "remote", "config", "other"),
    "phase": ("pending", "commentary", "partial_answer", "final_answer", "unspecified"),
    "turnState": ("inProgress", "completed", "failed", "interrupted"),
    "historyMode": ("legacy", "paginated"),
    "historyView": ("full", "summary", "notLoaded", "metadata", "initial", "items"),
    "cursorKind": ("none", "head", "continuation", "item", "invalid"),
    "direction": ("asc", "desc"),
    "scope": ("thread", "turn"),
    "section": ("pinned", "custom", "none", "any"),
    "commandShape": ("plain", "wrapped", "home", "listing", "gitVersion", "gitLocation", "architecture", "unsupported"),
    "failure": ("missing", "feature", "unknownThread", "cursor", "path", "policy", "options", "command", "storage", "invalid", "unsupported", "internal"),
}
DETAIL_COUNTS = ("contextWindow", "contextTokens", "requestedFlags", "appliedFlags", "copiedTurns", "turnCount", "itemCount", "limit", "returned", "argCount", "outputBytes", "timeoutMs", "outputCap")
DETAIL_FLAGS = ("afterSectionList", "parentProbe", "providerFallback", "fallbackAllowed", "timedOut", "exitOk", "hasBeforeThread", "isFork", "hasParent", "stdin", "tty", "rootCwd", "ephemeral", "hasHistory", "hasPath", "includeTurns", "hasBoundary", "hasThreadId", "emptyText", "trailingNewline", "turnHead", "itemHead", "next", "back", "streamed", "hasEnv", "capped", "initial", "excludeTurns", "hasCwd", "hasProject")


def safe_details(data):
    clean = {}
    if isinstance(data, dict):
        for key, allowed in DETAIL_ENUMS.items():
            if isinstance(data.get(key), str) and data[key] in allowed:
                clean[key] = data[key]
        for key in DETAIL_COUNTS:
            if type(data.get(key)) is int and 0 <= data[key] <= 2147483647:
                clean[key] = data[key]
        for key in DETAIL_FLAGS:
            if type(data.get(key)) is bool:
                clean[key] = data[key]
    return clean


def detail(**fields):
    row = CURRENT.get()
    if row is not None:
        row["protocol"] = {**row.get("protocol", {}), **safe_details(fields)}


class ProbeSequence:
    """Observe adjacent lookups without retaining client IDs or filenames."""

    def __init__(self):
        self.client = "other"
        self.section_at = None
        self.path_at = None
        self.parent_hash = None

    def observe(self, row, method, params, now):
        if not isinstance(params, dict):
            return
        if method == "initialize":
            info = params.get("clientInfo")
            if isinstance(info, dict):
                name = info.get("name")
                if name in ("codex_desktop", "desktop") or info.get("title") == "Codex Desktop":
                    self.client = "desktop"
                elif name in ("ios", "codex_ios", "codex_mobile", "mobile", "codex_android"):
                    self.client = "mobile"
        if method not in ("initialize", "threadSection/list", "thread/read", "fs/getMetadata"):
            return
        fields = {"clientKind": self.client}
        if method == "threadSection/list":
            self.section_at = now
        elif method == "thread/read" and not params.get("includeTurns"):
            if self.section_at is not None and now - self.section_at <= 3:
                fields["afterSectionList"] = True
        elif method == "fs/getMetadata":
            value = params.get("path")
            if isinstance(value, str) and 0 < len(value) <= 4096:
                path = PurePosixPath(value)
                if self.path_at is not None and now - self.path_at <= 3 and hash(path) == self.parent_hash:
                    fields["parentProbe"] = True
                self.path_at = now
                self.parent_hash = hash(path.parent) if path.parent != path else None
        row["protocol"] = fields


def request_detail(method, p):
    if CURRENT.get() is None:
        return
    if method == "experimentalFeature/enablement/set" and isinstance(p.get("enablement"), dict):
        detail(requestedFlags=len(p["enablement"]))
    probe = {
        "rollout/compress": "compression", "thread/prewarm": "prewarm",
        "mcpServer/event/stream/start": "mcpEvents", "account/sessions/list": "sessions",
        "thread/images/read": "images", "server/discover": "discover", "thread/sample": "sample",
        "account/authStatus/read": "auth", "remoteControl/enable": "remoteControl",
    }.get(method)
    if probe:
        detail(probe=probe)
    if method in ("thread/read", "thread/resume", "thread/delete", "thread/unsubscribe"):
        key = p.get("threadId")
        if isinstance(key, str) and re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[47][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", key):
            detail(threadKey="uuid" + key[14])
            CURRENT.get()["flow"] = ref("thread", key)
        else:
            detail(threadKey="other")
    if method in ("fs/getMetadata", "fs/watch") and isinstance(p.get("path"), str):
        leaf = p["path"].rstrip("/").rsplit("/", 1)[-1]
        detail(pathKind={"config.toml": "config", "settings.json": "config",
                         "package.json": "manifest", "Cargo.toml": "manifest", "pyproject.toml": "manifest",
                         ".git": "git", "AGENTS.md": "instructions", "AGENTS.override.md": "instructions",
                         ".codex": "workspace", ".codex-worktree": "workspace"}.get(leaf, "other"))
    if method in ("thread/start", "thread/fork", "thread/read", "thread/resume"):
        detail(ephemeral=p.get("ephemeral") is True, hasHistory=bool(p.get("history")),
               fallbackAllowed=p.get("allowProviderModelFallback") is True,
               hasPath=bool(p.get("path")), includeTurns=p.get("includeTurns") is True,
               hasBoundary=bool(p.get("lastTurnId") or p.get("beforeTurnId")),
               hasThreadId=bool(p.get("threadId")))
    if method in ("command/exec", "process/spawn"):
        a = p.get("command")
        if isinstance(a, list):
            if a[:1] == ["git"]:
                probes = {"rev-parse": "location", "worktree": "worktrees", "status": "status",
                          "remote": "remote", "config": "config"}
                detail(gitProbe=next((probes[x] for x in a[1:12] if isinstance(x, str) and x in probes), "other"))
            detail(commandShape="wrapped" if a[:2] == ["/bin/sh", "-c"] and len(a) >= 7 else "plain",
                   stdin=bool(p.get("streamStdin")), tty=bool(p.get("tty")), rootCwd=p.get("cwd")=="/",
                   argCount=len(a), hasEnv="env" in p, hasCwd=bool(p.get("cwd")),
                   streamed=bool(p.get("streamStdoutStderr")), timeoutMs=p.get("timeoutMs"),
                   outputCap=p.get("outputBytesCap"))
    elif method in ("thread/list", "thread/section/move", "threadSection/list"):
        from .library import PINNED_ID
        section = ("any" if "sectionId" not in p else "none" if p["sectionId"] is None
                   else "pinned" if p["sectionId"] == PINNED_ID else "custom")
        detail(section=section, hasBeforeThread=p.get("beforeThreadId") is not None, hasProject=bool(p.get("projectId")), limit=p.get("limit"))
    elif method in ("thread/resume", "thread/read", "thread/turns/list", "thread/items/list", "thread/items/read"):
        initial = p.get("initialTurnsPage")
        q = initial if isinstance(initial, dict) else p
        cursor = q.get("cursor")
        kind = ("none" if cursor is None else "item" if isinstance(cursor, dict)
                else "invalid" if not isinstance(cursor, str)
                else "head" if cursor.startswith("at:") else "continuation")
        detail(cursorKind=kind, direction=q.get("sortDirection"), scope="turn" if p.get("turnId") else "thread",
               historyView=q.get("itemsView"), limit=q.get("limit"), initial=isinstance(initial, dict),
               excludeTurns=bool(p.get("excludeTurns")))


def result_detail(method, p, result):
    if CURRENT.get() is None or not isinstance(result, dict):
        return
    if method == "experimentalFeature/enablement/set":
        detail(appliedFlags=len(result.get("enablement", {})))
    if method in ("thread/fork", "thread/read", "thread/resume", "thread/turns/list", "thread/items/list", "thread/items/read"):
        thread = result.get("thread") or {}
        page = result.get("initialTurnsPage") or result
        items = method.startswith("thread/items/")
        turns = [] if items else page.get("data", thread.get("turns", []))
        count = len(page["data"]) if items else sum(len(t.get("items", [])) for t in turns)
        detail(historyMode=thread.get("historyMode"), turnCount=len(turns), itemCount=count,
               next=bool(page.get("nextCursor")), back=bool(page.get("backwardsCursor")))
        if thread:
            detail(isFork=bool(thread.get("forkedFromId")), hasParent=bool(thread.get("parentThreadId")),
                   excludeTurns=bool(p.get("excludeTurns")))
            view = "initial" if "initialTurnsPage" in result else "full" if (
                p.get("includeTurns") if method == "thread/read" else not p.get("excludeTurns")
            ) else "metadata"
            detail(historyView=view, turnHead=bool(result.get("turnsBackwardsCursor")),
                   itemHead=bool(result.get("itemsBackwardsCursor")))
        elif items:
            detail(historyView="items")
    elif method in ("threadSection/list", "fs/readDirectory", "thread/list", "mcpServerStatus/list"):
        detail(returned=len(result.get("entries", result.get("data", []))), next=bool(result.get("nextCursor")))


def failure_detail(exc):
    # Error text is inspected locally only. Never copy exception data to the journal.
    if CURRENT.get() is None:
        return
    message = str(exc).lower()
    kind = ("missing" if isinstance(exc, FileNotFoundError) else
            "feature" if "experimental feature" in message or "feature enablement" in message else
            "unknownThread" if "unknown thread" in message else
            "unsupported" if isinstance(exc, NotImplementedError) else
            "cursor" if "cursor" in message or "anchor" in message or "insertion reference" in message else
            "path" if "workspace" in message or "directory" in message else
            "policy" if "environment" in message or "unbounded" in message else
            "options" if "timeout" in message or "options" in message else
            "command" if "command" in message or "shell" in message else
            "storage" if isinstance(exc, OSError) else
            "invalid" if isinstance(exc, (ValueError, TypeError, KeyError)) else "internal")
    detail(failure=kind)
