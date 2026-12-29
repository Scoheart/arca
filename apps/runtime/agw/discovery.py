"""Read native model metadata outside workspaces, once per enabled host."""

import asyncio
import contextlib
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import signal
import tempfile
import time

from . import config
from .catalog import ADAPTERS, create
from .model_lists import ANSI, display_name, parse_models, safe_slug
from .models import LEVELS, TRANSPORT_LEVELS, Model, default_level

PROBE_TIMEOUT = 40
PICKER_WAIT = 5
RETRY_DELAY = 15


def parse_agy(output):
    """Combine only variants whose slug and display suffix agree."""
    groups = {}
    for line in ANSI.sub("", output).splitlines():
        key, sep, name = line.partition("\t")
        name = name.strip()
        if (
            not sep
            or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,189}", key)
            or not safe_slug(key)
            or not display_name(name, "")
        ):
            continue
        family, _, level = key.rpartition("-")
        suffix = f" ({level})"
        if (
            family
            and level in LEVELS
            and name.lower().endswith(suffix)
            and name[: -len(suffix)].strip()
        ):
            title = name[: -len(suffix)].strip()
            rows = groups.setdefault(family, (title, {}))
            if rows[0] == title:
                rows[1][level] = key
        else:
            groups.setdefault(key, (name, {}))
    result = []
    for key, (name, variants) in groups.items():
        levels = tuple(level for level in LEVELS if level in variants)
        default = default_level(levels)
        result.append(
            Model(
                key,
                name,
                key,
                levels,
                default,
                tuple((level, variants[level]) for level in levels),
            )
        )
    return tuple(result)


def parse_sdk(kind, output):
    rows = json.loads(output)
    if not isinstance(rows, list):
        return ()
    items = {}
    preferred = None
    for row in rows:
        if not isinstance(row, dict) or not safe_slug(row.get("id")):
            continue
        key = row["id"]
        raw = row.get("efforts")
        levels = tuple(
            level
            for level in TRANSPORT_LEVELS.get(kind, ())
            if isinstance(raw, list) and level in raw
        )
        default = default_level(levels, row.get("default_effort"))
        items[key] = Model(
            key, display_name(row.get("name"), key), key, levels, default
        )
        if row.get("is_default") is True:
            preferred = key
    return tuple(sorted(items.values(), key=lambda m: m.id != preferred))


async def output_of(ctx, args):
    proc = await ctx.launch(args, stdin=False, limit=65536)
    try:
        data = bytearray()
        while chunk := await proc.stdout.read(65536):
            if len(data) + len(chunk) > 16_000_000:
                return ""
            data.extend(chunk)
        if await proc.wait() == 0:
            return data.decode("utf-8", errors="replace")
        return ""
    finally:
        # A helper can keep stdout open after the direct child has exited.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        if proc.returncode is None:
            await proc.communicate()


async def probe(profile):
    kind = profile.kind
    source = ADAPTERS[kind].models
    if (
        source.method == "manual"
        or profile.models != ("",)
        or profile.choice().native
        or not profile.command
    ):
        return ()
    parent = config.mkdir(config.HOME / "catalog-probes")
    with tempfile.TemporaryDirectory(dir=parent) as name:
        root = Path(name)
        isolated = replace(profile, root=root, discovered=(), preferred=None)
        ctx = isolated.context(
            {"cwd": str(root), "model": isolated.default}, root, None
        )
        if source.method == "env":
            for variable in source.args:
                key = ctx.env.get(variable)
                if safe_slug(key):
                    return (Model(key, key, key),)
            return ()
        if source.method == "rpc":
            entries = await create(ctx).catalog()
        elif source.method == "sdk":
            node = config.binary_path("node")
            if not node:
                return ()
            args = [node, str(config.BASE / "sdk/models.mjs"), kind, ctx.command]
            entries = parse_sdk(kind, await output_of(ctx, args))
        else:
            if source.method == "antigravity":
                # Even the authenticated CLI may only read its existing home.
                ctx.prefix = (
                    *ctx.prefix[:-1],
                    ctx.prefix[-1]
                    + "\n(deny file-write* (subpath "
                    + json.dumps(ctx.env["HOME"])
                    + "))",
                )
                ctx.env["TMPDIR"] = str(root) + "/"
            if source.method == "opencode":
                namespace = kind.upper()
                ctx.env[f"{namespace}_DISABLE_AUTOUPDATE"] = "1"
                ctx.env[f"{namespace}_DISABLE_MODELS_FETCH"] = "1"
                ctx.env.update(
                    XDG_DATA_HOME=str(root / "data"),
                    XDG_STATE_HOME=str(root / "state"),
                    XDG_CACHE_HOME=str(root / "cache"),
                )
            output = await output_of(ctx, (ctx.command, *source.args))
            if source.method == "antigravity":
                return parse_agy(output)
            entries = parse_models(source.method, output)
        # A list of installed providers need not imply an intended default.
        if entries and source.keep_automatic:
            return (isolated.choice(), *entries)
        return entries


class ModelDiscovery:
    """Single flight, bounded startup, stale-while-revalidate, no disk cache."""

    def __init__(self, profile, publish):
        self.profile = profile
        self.publish = publish
        self.source = (
            "native"
            if profile.discovered
            else "configured"
            if profile.models != ("",) or profile.choice().native
            else "automatic"
        )
        self.enabled = (
            profile.discover_models
            and self.source == "automatic"
            and ADAPTERS[profile.kind].models.method != "manual"
        )
        self.next_refresh = 0
        self.wait_until = 0
        self.task = None
        self.retry = None
        self.outcome = "idle" if self.enabled else "disabled"
        self.elapsed_ms = None

    def start(self, force=False):
        if not self.enabled or (self.task and not self.task.done()):
            return
        if force or time.monotonic() >= self.next_refresh:
            if self.retry:
                self.retry.cancel()
                self.retry = None
            if self.task is None:
                self.wait_until = time.monotonic() + PICKER_WAIT
            self.task = asyncio.create_task(self._refresh(initial=self.task is None))

    async def _refresh(self, *, initial):
        started = time.monotonic()
        self.outcome = "refreshing"
        try:
            entries = await asyncio.wait_for(probe(self.profile), PROBE_TIMEOUT)
            if entries:
                updated = replace(self.profile, discovered=entries)
                # Validate completely before swapping a working catalog.
                updated.choice()
                self.publish(updated)
                self.source = "native"
                self.outcome = "ok"
            else:
                self.outcome = "empty"
        except TimeoutError:
            self.outcome = "timeout"
            if initial and self.enabled:
                # One delayed retry for a cold network. A CLI with no account
                # (empty results) is never polled continuously.
                self.retry = asyncio.get_running_loop().call_later(
                    RETRY_DELAY, self.start, True
                )
        except Exception:
            # Never expose a native exception, login URL or provider diagnostic.
            self.outcome = "failed"
        finally:
            self.elapsed_ms = round((time.monotonic() - started) * 1000)
            self.next_refresh = time.monotonic() + (900 if self.outcome == "ok" else 60)

    async def ready(self, force=False):
        self.start(force)
        if not self.task:
            return
        if force:
            await asyncio.shield(self.task)
        elif (
            self.elapsed_ms is None
            and (remaining := self.wait_until - time.monotonic()) > 0
        ):
            # A slow provider must not block every protocol message in the
            # connection queue. The same lookup can still populate the menu.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.task), remaining)

    async def close(self):
        self.enabled = False
        if self.retry:
            self.retry.cancel()
            self.retry = None
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
