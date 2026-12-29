"""Connection-owned Pi conversations, sharing the host's admission and approval state."""

import asyncio
import copy
from collections import deque
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from . import diagnostics, dispatch, session_ops
from .store import Store


class Temporary:
    def __init__(self):
        self.sessions = {}
        self.closing = set()
        self.retired = deque(maxlen=128)

    def lookup_miss(self, key):
        if key in self.retired:
            return "expiredTemporary"
        return "absent"

    async def create(self, host, conn, method, params, delivery):
        if len(self.sessions) >= 32:
            raise ValueError("Too many temporary threads")
        # Share active slots, listeners, workers and approvals. The projection is
        # private: ordinary list, search, pin, archive and backup cannot see it.
        child = copy.copy(host)
        child.store = Store(None)
        child.owner = conn
        child.parent = host
        child.scratch = None
        # Only this isolated projection can opt in. The durable constructor
        # still rejects ephemeral=True on every unsupported backend.
        request = dict(params, ephemeral=False)
        try:
            # Desktop background tasks may request a helper model unavailable
            # on this host. Never substitute a regular chat's selected model.
            model = request.get("model")
            if (method == "thread/start" and request.get("allowProviderModelFallback") is True
                    and isinstance(model, str) and model and model not in host.profile.catalog):
                request["model"] = host.profile.default
                request["reasoningEffort"] = host.default_effort
                diagnostics.detail(providerFallback=True)
            if method == "thread/fork":
                response = await session_ops._fork(child, conn, request, delivery, source_host=host)
            else:
                response = await child.dispatch(conn, method, request, delivery)
            key = response["thread"]["id"]
            self.sessions[key] = child
            return response
        except BaseException:
            child.store.close()
            raise

    async def route(self, host, conn, method, params, delivery):
        key = params.get("threadId")
        child = self.sessions[key]
        if child.owner is not conn:
            diagnostics.detail(lookup="differentConnection")
            raise ValueError("Unknown thread")
        if method in ("thread/unsubscribe", "thread/delete"):
            if method == "thread/delete":
                delivery.notify(key, "thread/deleted", threadId=key)
            await self.retire(key)
            return {} if method == "thread/delete" else {"status": "unsubscribed"}
        if method not in dispatch.THREAD_METHODS | {"thread/readState/update", "thread/goal/get"} or method in {
            "thread/archive", "thread/unarchive",
        }:
            raise ValueError("Operation unavailable for a temporary thread")
        child.profile = host.profile
        child.default_effort = host.default_effort
        return await child.dispatch(conn, method, params, delivery)

    def retire(self, key):
        child = self.sessions.pop(key)
        self.retired.append(key)

        async def cleanup():
            try:
                if run := child.active.get(key):
                    await run.interrupt()
                await child.release(key)
            finally:
                child.failed.discard(key)
                child.listeners.pop(key, None)
                child.store.close()
                if child.scratch:
                    child.scratch.cleanup()

        task = asyncio.create_task(cleanup())
        self.closing.add(task)
        task.add_done_callback(self.closing.discard)
        return task

    def disconnect(self, conn):
        for key, child in tuple(self.sessions.items()):
            if conn is None or child.owner is conn:
                self.retire(key)

    async def close(self):
        self.disconnect(None)
        await asyncio.gather(*self.closing)


def state(child, directory):
    if not child.scratch:
        child.scratch = TemporaryDirectory(dir=directory, prefix="temporary-")
    return Path(child.scratch.name)


def profile_for_turn(profile, meta):
    if meta.get("_tempReadOnly"):
        return replace(profile, options={k: v for k, v in profile.options.items() if k != "pi_write_root"})
    return profile
