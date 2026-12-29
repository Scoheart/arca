"""Project native tool events onto Codex cards, never onto executable commands."""

import json
from pathlib import Path
import re
import shlex
import time

from .store import uid
from .workspace import check_relative, WorkspaceError

READ = {"read", "readfile", "view", "viewfile", "fileread", "openfile"}
LIST = {"list", "ls", "listdir", "listdirectory", "listfiles"}
SEARCH = {
    "grep",
    "glob",
    "grepsearch",
    "search",
    "findbyname",
    "searchfiles",
    "searchweb",
    "websearch",
    "codesearch",
    "searchcode",
    "filesearch",
}
SHELL = {
    "bash",
    "shell",
    "shellcommand",
    "runcommand",
    "runshell",
    "runshellcommand",
    "execute",
    "execcommand",
}
PATHS = (
    "path",
    "filepath",
    "absolutepath",
    "targetfile",
    "filename",
    "file",
    "directorypath",
    "directory",
    "searchpath",
    "dirpath",
    "dir",
)
QUERIES = ("query", "searchquery", "pattern", "searchterm", "glob", "q")
COMMANDS = ("commandline", "command", "cmd", "script")
RANGES = {
    "startline": "start-line",
    "endline": "end-line",
    "byteoffset": "byte-offset",
    "offset": "offset",
    "limit": "limit",
}
FIELDS = {"name", "domain", *PATHS, *QUERIES, *COMMANDS, *RANGES}
# Arguments may be copied to a phone and persisted with the conversation.
# Use only known scalar fields, never a raw dictionary, patch or request body.
SECRET = re.compile(
    r"(?i)(?:\b(?:authorization|bearer|cookie|password|passwd|secret|token|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|[a-z0-9_]+_(?:key|token|secret|password))\b"
    r"""["']?\s*[:=\s]|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|aig_|AIza)[\w-]{8,}|"""
    r"https?://[^\s]*[?@#]|-----BEGIN .*KEY|eyJ[\w-]{12,}\.)"
)


def normalized(key):
    return key.lower().replace("_", "").replace("-", "") if isinstance(key, str) else ""


def scalar(value, limit=400):
    if not isinstance(value, str):
        return ""
    if len(value) > 16384 or SECRET.search(value):
        return "[redacted]"
    value = "".join(c if c.isprintable() else " " for c in value).strip()
    return value if len(value) <= limit else value[:limit] + "…"


def parameters(value):
    if isinstance(value, str) and len(value) <= 65536:
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    if not isinstance(value, dict):
        return {}
    return {
        key: v
        for k, v in value.items()
        if isinstance(k, str)
        and len(k) <= 64
        and (key := normalized(k)) in FIELDS
        and (type(v) is int or (isinstance(v, str) and v and len(v) <= 16384))
    }


def exit_code(*records):
    """A tool completing successfully does not imply a process exited with 0."""
    for record in records:
        if isinstance(record, dict):
            for key in ("exitCode", "exit_code", "ExitCode"):
                code = record.get(key)
                if type(code) is int and -(2**31) <= code < 2**31:
                    return code
    return None


def file_label(value, cwd):
    if not isinstance(value, str) or not value or len(value) > 4096:
        return ""
    if SECRET.search(value) or "://" in value:
        return "[redacted]"
    path = Path(value)
    if path.is_absolute() and path.is_relative_to(cwd):
        path = path.relative_to(cwd)
    try:
        check_relative(path)
    except WorkspaceError:
        return "[redacted]"
    if path.is_absolute():
        path = Path("…") / path.name
    return scalar(str(path), 512)


def describe(name, args, command, cwd):
    kind = normalized(name)

    def first(*keys):
        return next((args[k] for k in keys if k in args and args[k] is not None), None)

    if kind in SHELL:
        command = first(*COMMANDS) or command
    if command:
        return scalar(command, 16384) or name, []

    path = file_label(first(*PATHS), cwd)
    query = scalar(first(*QUERIES))
    parts = [name]
    if query and kind in SEARCH:
        parts.append(shlex.quote(query))
        domain = scalar(first("domain"), 160)
        if domain:
            parts.extend(("--domain", shlex.quote(domain)))
    if path:
        parts.append(shlex.quote(path))
    if kind in READ | SEARCH | LIST:
        for key, label in RANGES.items():
            number = args.get(key)
            if type(number) is int and 0 <= number <= 2**53:
                parts.extend(("--" + label, str(number)))
    display = " ".join(parts)
    if kind in READ and path:
        return display, [
            dict(type="read", command=display, name=Path(path).name, path=path)
        ]
    if kind in LIST:
        return display, [dict(type="listFiles", command=display, path=path or None)]
    if kind in SEARCH and query:
        return display, [
            dict(type="search", command=display, query=query, path=path or None)
        ]
    return display, []


class PiCall:
    """Pi MCP and codemode calls have no shell process or exit code."""

    @classmethod
    def from_name(cls, name):
        if name == "codemode":
            return cls("dynamicToolCall", name)
        if isinstance(name, str) and len(name) <= 128 and scalar(name, 128) == name:
            match = re.fullmatch(r"mcp__([A-Za-z0-9_.-]+?)__([A-Za-z0-9_.-]+)", name)
            if match:
                return cls("mcpToolCall", match[2], server=match[1])
        return None

    def __init__(self, kind, tool, **extra):
        self.started = time.monotonic_ns()
        self.item = dict(type=kind, id=uid(), status="inProgress", tool=tool, arguments={}, **extra)
        self.partial = ""

    def matches(self, command):
        return False

    def describe(self, event):
        # Never publish nested tool arguments or codemode source.
        pass

    def finish(self, event):
        ok = event.get("ok") is True
        duration = event.get("durationMs")
        if type(duration) is not int or not 0 <= duration < 2**53:
            duration = (time.monotonic_ns() - self.started) // 1_000_000
        self.item.update(status="completed" if ok else "failed", durationMs=duration)
        text = str(event.get("output") or self.partial)[-65536:]
        if self.item["type"] == "dynamicToolCall":
            self.item.update(success=ok, contentItems=[dict(type="inputText", text=text)] if text else [])
        elif ok:
            self.item["result"] = dict(content=[dict(type="text", text=text)] if text else [])
        else:
            self.item["error"] = dict(message=text or "Tool call did not complete")
        return self.item


class ToolCard:
    """Keep approval identity and transient inputs out of the public thread item."""

    def __init__(self, event, cwd, native_cwd):
        self.started = time.monotonic_ns()
        self.native_cwd = Path(native_cwd)
        self.name = scalar(event.get("name"), 128) or "tool"
        self.original = event.get("command")
        self.fields = {}
        self.item = dict(
            type="commandExecution",
            id=uid(),
            cwd=cwd,
            status="inProgress",
            command=self.name,
            commandActions=[],
            aggregatedOutput="",
        )
        self.describe(event)

    def describe(self, event):
        name = scalar(event.get("name"), 128) or self.name
        raw = event.get("command")
        args = event.get("parameters")
        if isinstance(raw, str) and raw.lstrip().startswith(("{", "[")):
            # SDK bridges may serialize arguments into the legacy command field.
            try:
                decoded = json.loads(raw) if len(raw) <= 65536 else None
            except (ValueError, RecursionError):
                # A shell test or command group can start with the same prefix.
                if normalized(name) not in SHELL or not raw.lstrip().startswith(
                    ("[ ", "[[ ", "{ ")
                ):
                    raw = None
            else:
                if args is None:
                    args = decoded
                raw = None
        self.fields.update(parameters(args))
        args = self.fields
        if (
            name == "tool"
            and normalized(args.get("name")) in READ | SEARCH | LIST | SHELL
        ):
            name = scalar(args["name"], 128)
        if args and raw == name:
            raw = None
        if not args and not raw and self.item["command"] != self.name:
            return
        self.name = name
        display, actions = describe(name, args, raw, self.native_cwd)
        if display != name or self.item["command"] in ("tool", name):
            self.item.update(command=display, commandActions=actions)

    def matches(self, command):
        return (self.original or self.name) == command

    def finish(self, event):
        self.describe(event)
        elapsed = (time.monotonic_ns() - self.started) // 1_000_000
        duration = event.get("durationMs")
        code = exit_code(event)
        if code is not None:
            self.item["exitCode"] = code
        ok = event.get("ok") and not self.item.get("exitCode")
        self.item.update(
            status="completed" if ok else "failed",
            durationMs=duration
            if type(duration) is int and 0 <= duration < 2**53
            else elapsed,
            aggregatedOutput=str(event.get("output") or self.item["aggregatedOutput"])[
                -65536:
            ],
        )
        return self.item
