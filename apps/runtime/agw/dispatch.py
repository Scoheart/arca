"""Request/reply boundary. Never echo request parameters or native exceptions."""

import asyncio
import contextlib
import errno
import json
import sqlite3
import uuid
from functools import cache

from .config import BASE
from . import assets, compat, diagnostics, host_ops, library
from .protocol import NEUTRAL
from .session_ops import METHODS as SESSION_METHODS
from .workspace import METHODS, DirectoryPreparationError, WorkspaceError


THREAD_METHODS = frozenset(
    {
        "thread/unsubscribe",
        "thread/resume",
        "thread/read",
        "thread/turns/list",
        "thread/items/list",
        "thread/items/read",
        "thread/archive",
        "thread/unarchive",
        "thread/name/set",
        "thread/settings/update",
        "turn/start",
        "turn/interrupt",
        "turn/steer",
        "turn/settings/update",
        *(
            "thread/queue/" + m
            for m in ("list", "add", "update", "delete", "reorder", "start")
        ),
    }
)

# This list is only for diagnostics. Seeing a method in the schema never
# grants permission to invoke it. Keep the fallback usable without a build.
KNOWN = frozenset(
    {
        *THREAD_METHODS,
        *SESSION_METHODS,
        *assets.METHODS,
        *host_ops.METHODS,
        *compat.METHODS,
        *library.METHODS,
        *NEUTRAL,
        *METHODS,
        "initialize",
        "initialized",
        "thread/list",
        "thread/loaded/list",
        "thread/start",
        "config/read",
        "config/value/write",
        "config/batchWrite",
        "model/list",
        "collaborationMode/list",
        "modelProvider/list",
        "modelProvider/capabilities/read",
        "remoteControl/status/read",
        "environment/status",
        "environment/info",
        "project/list",
        "project/read",
        "fs/writeFile",
    }
)


SAFE = {
    "Thread is busy",
    "Host concurrency limit reached",
    "Gateway concurrency limit reached",
    "Thread is archived",
    "Turn is not active",
    "Active steering unavailable",
    "Start another thread to change model",
    "Start another thread to change directory",
    "Model not published for this host",
    "Unknown thread",
    "Only text input is supported",
    "Cannot relax execution policy",
    "Cannot change execution policy",
    "Only directory listing is available",
    "Invalid cursor",
    "Unsupported reasoning effort",
    "Invalid preferences path",
    "Stale preferences",
    "Unsupported setting",
    "Malformed picker edit",
    "Conflicting picker edits",
    "Cannot change model provider",
    "Unsupported service tier",
    "Unsupported profile setting",
    "Unsupported model setting",
    "Unknown submission",
    "Invalid submission ID",
    "Submission already started",
    "Queue full",
    "Invalid order",
    "Use thread/settings/update for subsequent turns",
    "Unsupported thread configuration",
    "Temporary threads are not supported by this host",
    "Text input required",
    "Invalid or oversized prompt",
    "Unknown project",
    "Workspace moved",
}


@cache
def schema_methods():
    path = (
        BASE
        / "transport/target/vendor/codex/codex-rs/app-server-protocol/schema/json/ClientRequest.json"
    )
    try:
        return frozenset(
            name
            for req in json.loads(path.read_text())["oneOf"]
            for name in req["properties"]["method"]["enum"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return frozenset()


def method_name(method):
    # No request ID, path, raw error, prompt or unmatched input in diagnostics.
    if isinstance(method, str) and (method in KNOWN or method in schema_methods()):
        return method
    return "unknown"


def failure(exc):
    code, reason = -32602, "Invalid or out-of-scope request"
    if isinstance(exc, NotImplementedError):
        code, reason = -32601, "Method not supported by this host"
    elif isinstance(exc, DirectoryPreparationError) and exc.__cause__:
        return failure(exc.__cause__)
    elif isinstance(exc, WorkspaceError):
        reason = str(exc)
    elif isinstance(exc, OSError):
        # Match app-server map_fs_error. Filesystem failures (including
        # exclusive collisions) differ from invalid paths or parameters.
        if exc.errno != errno.EINVAL:
            code = -32603
        reason = {
            errno.EEXIST: "File exists (os error 17)",
            errno.ENOENT: "Workspace path does not exist",
            errno.ENOTDIR: "Expected a directory without links",
            errno.ELOOP: "Workspace link not allowed",
            errno.EACCES: "Workspace access denied",
            errno.EPERM: "Workspace access denied",
        }.get(exc.errno, "Workspace operation failed")
        if exc.errno in (errno.ENOSPC, errno.EIO, errno.EMFILE, errno.EROFS):
            code = -32603
            reason = "Host storage unavailable"
    elif isinstance(exc, (ValueError, RuntimeError)) and str(exc) in SAFE:
        reason = str(exc)
    elif isinstance(exc, sqlite3.Error):
        code, reason = -32603, "Session storage unavailable"
    elif not isinstance(exc, (ValueError, KeyError, TypeError, OverflowError)):
        code, reason = -32603, "Gateway request failed"
    return code, reason


class Delivery:
    """Commit state once; publish notifications only after the request reply.

    A broken reply channel must not orphan an accepted turn. The caller can
    resume using the durable thread and retry using the same client message ID.
    """

    def __init__(self, host):
        self.host = host
        self.acknowledged = asyncio.Event()
        self.notices = []
        self.resume_notice = None
        self.request_id = None

    def notify(self, key, method, **params):
        self.notices.append((key, method, params))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.acknowledged.set()
        for key, method, params in self.notices:
            await self.host.notify(key, method, **params)


async def handle(host, conn, message, trace=None):
    if not isinstance(message, dict) or host.closed:
        return
    if "method" not in message:
        host.approval_response(conn, message)
        return
    ident = message.get("id")
    if type(ident) not in (int, str):
        return
    method, params = message["method"], message.get("params")
    if params is None:
        params = {}
    async with Delivery(host) as delivery:
        try:
            if not isinstance(params, dict) or not isinstance(method, str):
                raise ValueError()
            with contextlib.suppress(Exception):
                diagnostics.request_detail(method, params)
            delivery.request_id = ident
            result = await host.dispatch(conn, method, params, delivery)
            with contextlib.suppress(Exception):
                diagnostics.result_detail(method, params, result)
            response = {"result": result}
            code = 0
        except Exception as exc:
            with contextlib.suppress(Exception):
                diagnostics.failure_detail(exc)
            code, reason = failure(exc)
            if trace is not None:
                trace["reason"] = reason
            error = {"code": code, "message": f"{method_name(method)}: {reason}"}
            # Desktop classifies misses by the native server's error strings.
            # Only a canonical thread UUID may be returned to its own requester.
            # Keep the journal reason static, including on malformed inputs.
            if reason == "Unknown thread" and method in ("thread/read", "thread/resume", "thread/turns/list"):
                key = params.get("threadId")
                if isinstance(key, str) and len(key) == 36:
                    with contextlib.suppress(ValueError):
                        parsed = uuid.UUID(key)
                        if str(parsed) == key and parsed.version in (4, 7):
                            code = error["code"] = -32600
                            prefix = ("no rollout found for thread id " if method == "thread/resume"
                                      else "thread not loaded: ")
                            error["message"] = prefix + str(parsed)
            if method == "fs/getMetadata" and isinstance(exc, OSError):
                # Desktop compares the exact OS message when probing ancestors.
                if exc.errno == errno.ENOENT:
                    error["message"] = "No such file or directory (os error 2)"
                elif exc.errno == errno.ENOTDIR:
                    error["message"] = "Not a directory (os error 20)"
            if isinstance(exc, DirectoryPreparationError):
                error["data"] = {"directoryClaimAttempted": False}
            response = {"error": error}
        try:
            reply = dict(id=ident, **response)
            if code == 0 and delivery.resume_notice and hasattr(conn, "send_resume"):
                await conn.send_resume(reply, delivery.resume_notice)
            else:
                await conn(reply)
                if code == 0 and delivery.resume_notice:
                    await conn(delivery.resume_notice)
        except (OSError, RuntimeError, TimeoutError, asyncio.CancelledError):
            host.disconnect(conn)
            raise
        return code
