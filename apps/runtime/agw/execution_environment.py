"""Local-only macOS launch settings. Never take a path or command from the client."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile

# The desktop and worker share tool identifiers, never credentials or tokens.
TOOLS = {
    "grok": (".grok",),
    "claude": (".claude", ".claude.json", ".local/share/claude"),
    "gemini": (".gemini",),
}


@dataclass(frozen=True)
class Environment:
    mode: str = "isolated"
    tools: tuple[str, ...] = ()


def read(gateway: Path, key: str) -> Environment:
    if sys.platform != "darwin":
        return Environment()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", key):
        raise ValueError("Invalid profile")
    folder = gateway / "environments"
    try:
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Unsafe local environment directory")
        path = folder / (key + ".json")
        if path.is_symlink():
            raise ValueError("Unsafe local environment")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return Environment("native")
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 2048):
            raise ValueError("Unsafe local environment")
        data = json.loads(stream.read(2049))
    if not isinstance(data, dict) or set(data) != {"mode", "tools"}:
        raise ValueError("Invalid local environment")
    mode, tools = data["mode"], data["tools"]
    if (mode not in ("native", "shared", "isolated") or not isinstance(tools, list)
            or (mode == "shared") != bool(tools)
            or not all(isinstance(k, str) and k in TOOLS for k in tools)):
        raise ValueError("Invalid local environment")
    return Environment(mode, tuple(sorted(set(tools))))


# Runtime data and lock files are writable, CLI installations, settings and
# extensions remain read-only. A tool may require a separate interactive login
# on the Mac when a refresh needs to update the credential store.
RUNTIME_DATA = {
    "grok": ("logs", "sessions", "process-records", "models_cache.json",
             "models_cache.json.lock", "settings_cache.json", "settings_cache.json.lock",
             "auth.json.lock", "auth.json.commit.lock", "managed_config.lock",
             ".config-init.lock", "active_sessions.lock", "active_sessions.json",
             "trusted_folders.toml.lock", "memtrace", "runtime", "upload_queue"),
    "claude": ("cache", "debug", "projects", "todos", "session-env", "statsig", "telemetry"),
    "gemini": ("tmp", "history", "telemetry"),
}


def _launcher(folder, name, user):
    # Each tool gets the real HOME only in its child process. Do not mutate
    # the isolated home or leave credential symlinks behind on mode changes.
    candidate = user / ".local/bin" / name
    executable = next((p for p in (candidate, Path("/opt/homebrew/bin") / name,
                                   Path("/usr/local/bin") / name) if p.is_file()), candidate)
    text = ("#!/bin/sh\nunset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME\n"
            f"export HOME={shlex.quote(str(user))}\n"
            f'exec {shlex.quote(str(executable))} "$@"\n')
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as out:
        out.write(text)
        os.fchmod(out.fileno(), 0o700)
    os.replace(out.name, folder / name)
    return executable


def configure(setting, gateway, env, mkdir):
    """Return sandbox additions. The real user home is never a subpath grant."""
    if setting.mode == "isolated":
        return [], []
    user = Path.home()
    reads, writes = [], []
    if setting.mode == "native":
        env["HOME"] = str(user)
        for key, suffix in (("CONFIG", ".config"), ("DATA", ".local/share"),
                            ("CACHE", ".cache"), ("STATE", ".local/state")):
            env[f"XDG_{key}_HOME"] = str(user / suffix)
        bins = [user / ".local/bin", user / "bin"]
        reads.extend(bins)
        names = TOOLS
    else:
        names = setting.tools
        folder = mkdir(gateway / "environment-bin" / "-".join(names))
        bins = [folder]
        reads.append(folder)
        for name in names:
            reads.append(_launcher(folder, name, user))
    env["PATH"] = os.pathsep.join([*map(str, bins), env["PATH"]])
    for name in names:
        for item in TOOLS[name]:
            path = user / item
            if not path.is_symlink():
                reads.append(path)
                if item == "." + name:
                    writes.extend(path / part for part in RUNTIME_DATA[name])
    return reads, writes
