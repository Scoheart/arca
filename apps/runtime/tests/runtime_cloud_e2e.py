"""Repeatable Agent Gateway ↔ AI Gateway HTTP E2E using only synthetic state.

Run with `uv run --no-project --with jwcrypto --python 3.12 python -B tests/runtime_cloud_e2e.py`.
The one-time fixture token and session cookie stay in memory and are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agw import engine, runtime
from agw.backend import Backend
from agw.config import Profile
from agw.engine import Host

READY_PREFIX = "AGENT_GATEWAY_E2E_READY "
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
CLOUD_DEFAULT = (
    Path(__file__).resolve().parents[4] / "ai-gateway"
)


class SyntheticBackend(Backend):
    capabilities = frozenset({"approve"})

    async def run(self, prompt, emit, approve):
        if prompt.startswith("synthetic-approval-"):
            granted = await approve(
                {"command": "write synthetic-e2e.txt", "reason": "Synthetic approval"}
            )
            await emit(
                {"type": "text", "delta": "approved" if granted else "not-approved"}
            )
        elif prompt == "synthetic-cancel-wait":
            await emit({"type": "text", "delta": "waiting-for-cancel"})
            await asyncio.Event().wait()
        else:
            await emit({"type": "text", "delta": "synthetic-echo: " + prompt})


def _child_env(agent_id, model_id):
    # Inherit only process plumbing. No application, database, cloud, or auth env.
    allowed = {
        "PATH",
        "HOME",
        "TMPDIR",
        "TMP",
        "TEMP",
        "LANG",
        "LC_ALL",
        "FNM_DIR",
        "FNM_MULTISHELL_PATH",
    }
    result = {key: value for key, value in os.environ.items() if key in allowed}
    result.update(AGW_E2E_PUBLIC_ROUTES="1", AGW_E2E_AGENT_ID=agent_id, AGW_E2E_MODEL_ID=model_id)
    return result


def _stop(process):
    if process.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


def _start_fixture(cloud_root, agent_id, model_id):
    command = [
        "fnm",
        "exec",
        "--using",
        "v26.15.1",
        "pnpm",
        "--filter",
        "@ai-gateway/control-plane",
        "exec",
        "tsx",
        "--tsconfig",
        "../../tsconfig.base.json",
        "test/agent-gateway-e2e-server.ts",
    ]
    ready_queue: queue.Queue[dict | None] = queue.Queue(maxsize=1)
    process = subprocess.Popen(
        command,
        cwd=cloud_root,
        env=_child_env(agent_id, model_id),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    def drain_stdout():
        assert process.stdout is not None
        for line in process.stdout:
            if not line.startswith(READY_PREFIX):
                continue
            try:
                ready = json.loads(line[len(READY_PREFIX) :])
            except (ValueError, RecursionError):
                continue
            if isinstance(ready, dict):
                with contextlib.suppress(queue.Full):
                    ready_queue.put_nowait(ready)
        with contextlib.suppress(queue.Full):
            ready_queue.put_nowait(None)

    threading.Thread(
        target=drain_stdout, daemon=True, name="agw-e2e-fixture-pipe"
    ).start()
    try:
        ready = ready_queue.get(timeout=90)
    except queue.Empty:
        _stop(process)
        raise RuntimeError("Synthetic Cloud fixture readiness timed out") from None
    if ready is None or process.poll() is not None:
        _stop(process)
        raise RuntimeError("Synthetic Cloud fixture exited before readiness")
    required = (
        "baseUrl",
        "workspaceId",
        "cookie",
        "deviceId",
        "deviceToken",
        "agentId",
        "modelId",
    )
    if any(not isinstance(ready.get(key), str) or not ready[key] for key in required):
        _stop(process)
        raise RuntimeError("Synthetic Cloud fixture envelope is invalid")
    return process, ready


async def _http(session, method, url, headers, payload=None, expected=(200,)):
    async with session.request(method, url, headers=headers, json=payload) as response:
        if response.status not in expected:
            raise RuntimeError("Synthetic Cloud HTTP request failed")
        if response.status == 204:
            return None
        return await response.json()


async def _exercise(ready):
    base, agent_id, model_id = ready["baseUrl"], ready["agentId"], ready["modelId"]
    web_headers = {
        "Cookie": ready["cookie"],
        "X-Workspace-ID": ready["workspaceId"],
        "Origin": base,
        "Content-Type": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=35, connect=3, sock_read=32)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        with tempfile.TemporaryDirectory(prefix="agw-cloud-e2e-") as temporary:
            temp = Path(temporary).resolve()
            project = temp / "project"
            project.mkdir()
            profile = Profile(
                agent_id, "echo", "Synthetic Cloud Echo", "", project, (model_id,), {}
            )
            cfg = SimpleNamespace(
                profiles={agent_id: profile},
                approval=2,
                limit=4,
                global_limit=4,
                idle=30,
                worker_silence=10,
            )
            previous_home = engine.HOME
            engine.HOME = temp / "host-state"
            try:
                host = Host(
                    cfg,
                    profile,
                    "synthetic-e2e-account",
                    {"status": "connected"},
                    SyntheticBackend,
                )
                host_errors = []
                original_host_request = host.request

                async def tracked_host_request(connection, method, params):
                    try:
                        return await original_host_request(connection, method, params)
                    except Exception as exc:
                        host_errors.append(
                            method + ":" + runtime.safe_text(str(exc), 200)
                        )
                        raise

                host.request = tracked_host_request
                local = runtime.Runtime(
                    SimpleNamespace(cfg=cfg, hosts={agent_id: host}), temp / "runtime"
                )
                try:
                    await local.configure(
                        "bind",
                        {
                            "endpoint": base + "/api/agent/v1",
                            "deviceId": ready["deviceId"],
                            "token": ready["deviceToken"],
                            "accountScope": "synthetic-e2e-scope",
                            "allowedAgents": [agent_id],
                            "allowedModels": {agent_id: [model_id]},
                            "enabled": False,
                        },
                    )
                    history = {"version": 1, "agentId": agent_id, "threadId": str(uuid.uuid4()),
                               "turns": [{"turnId": str(uuid.uuid4()), "status": "completed",
                                          "startedAt": 1700000000, "completedAt": 1700000001,
                                          "userText": "synthetic question", "assistantText": "synthetic answer"}]}
                    from agw.runtime_history import RuntimeHistoryClient
                    importer = RuntimeHistoryClient(local.binding.load())
                    if await importer.post(history) != {"accepted": 1, "alreadyPresent": 0, "conflicts": 0}:
                        raise RuntimeError("History import failed")
                    if await importer.post(history) != {"accepted": 0, "alreadyPresent": 1, "conflicts": 0}:
                        raise RuntimeError("History import was not idempotent")
                    await local.configure("connect")

                    async def web(method, path, payload=None, expected=(200,)):
                        return await _http(
                            http,
                            method,
                            base + "/api/agent/v1" + path,
                            web_headers,
                            payload,
                            expected,
                        )

                    async def task_until(task_id, states, timeout_s=20):
                        end = time.monotonic() + timeout_s
                        last_status = "missing"
                        while time.monotonic() < end:
                            data = await web(
                                "GET", "/tasks?limit=100&deviceId=" + ready["deviceId"]
                            )
                            task = next(
                                (row for row in data["tasks"] if row["id"] == task_id),
                                None,
                            )
                            if task and task["status"] in states:
                                return task
                            if task:
                                last_status = task["status"]
                                if task["status"] in {"failed", "rejected"}:
                                    policy = local.effective_policy(
                                        agent_id, local.binding.load()
                                    )
                                    raise RuntimeError(
                                        "Synthetic Cloud task was rejected (local policy enabled="
                                        + str(policy["enabled"])
                                        + ", modelAllowed="
                                        + str(model_id in policy["allowedModels"])
                                        + ", hostError="
                                        + (host_errors[-1] if host_errors else "none")
                                        + ")"
                                    )
                            await asyncio.sleep(0.1)
                        result_row = local.outbox.db.execute(
                            "SELECT result FROM commands ORDER BY created DESC LIMIT 1"
                        ).fetchone()
                        result = (
                            json.loads(result_row[0])
                            if result_row and result_row[0]
                            else {}
                        )
                        receipt_hint = (
                            result.get("error", "") if isinstance(result, dict) else ""
                        )
                        raise RuntimeError(
                            "Synthetic Cloud task state timed out (last status: "
                            + last_status
                            + "; local rejection: "
                            + runtime.safe_text(receipt_hint, 128)
                            + ")"
                        )

                    async def create(prompt, *, session_id=None, scheduled_at=None):
                        payload = {
                            "deviceId": ready["deviceId"],
                            "agentId": agent_id,
                            "prompt": prompt,
                            "clientId": str(uuid.uuid4()),
                            "model": model_id,
                        }
                        if session_id:
                            payload["sessionId"] = session_id
                        if scheduled_at:
                            payload["scheduledAt"] = scheduled_at
                        return await web("POST", "/tasks", payload, (201,))

                    first = await create("synthetic-first-turn")
                    await task_until(first["task"]["id"], {"completed"})
                    detail = await web("GET", "/sessions/" + first["session"]["id"])
                    if (
                        detail["session"].get("threadId") is None
                        or len(detail["turns"]) != 1
                    ):
                        raise RuntimeError(
                            "Synthetic Echo session/turn was not persisted"
                        )

                    resumed = await create(
                        "synthetic-resumed-turn", session_id=first["session"]["id"]
                    )
                    await task_until(resumed["task"]["id"], {"completed"})
                    detail = await web("GET", "/sessions/" + first["session"]["id"])
                    if len(detail["turns"]) != 2:
                        raise RuntimeError(
                            "Synthetic session continuation was not persisted"
                        )

                    scheduled_at = (
                        (datetime.now(UTC) + timedelta(seconds=5))
                        .isoformat(timespec="milliseconds")
                        .replace("+00:00", "Z")
                    )
                    scheduled = await create(
                        "synthetic-scheduled-turn", scheduled_at=scheduled_at
                    )
                    if scheduled["task"]["status"] != "scheduled":
                        raise RuntimeError("Synthetic scheduled task was not queued")
                    await task_until(
                        scheduled["task"]["id"], {"completed"}, timeout_s=25
                    )

                    cancellable = await create("synthetic-cancel-wait")
                    await task_until(cancellable["task"]["id"], {"running"})
                    cancelled = await web(
                        "POST", "/tasks/" + cancellable["task"]["id"] + "/cancel", {}
                    )
                    if cancelled["task"]["status"] not in {"cancelling", "cancelled"}:
                        raise RuntimeError("Synthetic cancel was not accepted")
                    await task_until(
                        cancellable["task"]["id"], {"cancelled"}, timeout_s=10
                    )

                    approved = await create("synthetic-approval-accept")
                    await task_until(approved["task"]["id"], {"waitingApproval"})
                    rows = await web(
                        "GET",
                        "/approvals?limit=100&deviceId="
                        + ready["deviceId"]
                        + "&status=pending",
                    )
                    approval = next(
                        (
                            row
                            for row in rows["approvals"]
                            if row.get("taskId") == approved["task"]["id"]
                        ),
                        None,
                    )
                    if not approval:
                        raise RuntimeError("Synthetic approval event was not received")
                    result = await web(
                        "POST", "/approvals/" + approval["id"], {"decision": "accept"}
                    )
                    if result["approval"]["status"] != "accepted":
                        raise RuntimeError(
                            "Synthetic approval decision was not accepted"
                        )
                    await task_until(
                        approved["task"]["id"], {"completed"}, timeout_s=10
                    )

                    expiring = await create("synthetic-approval-expire")
                    await task_until(expiring["task"]["id"], {"waitingApproval"})
                    end = time.monotonic() + 12
                    while time.monotonic() < end:
                        rows = await web(
                            "GET", "/approvals?limit=100&deviceId=" + ready["deviceId"]
                        )
                        if any(
                            row.get("taskId") == expiring["task"]["id"]
                            and row["status"] == "expired"
                            for row in rows["approvals"]
                        ):
                            break
                        await asyncio.sleep(0.1)
                    else:
                        raise RuntimeError(
                            "Synthetic approval expiry did not reach Cloud"
                        )
                finally:
                    await local.close()
                    await host.close()
            finally:
                engine.HOME = previous_home


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud-root", type=Path, default=CLOUD_DEFAULT)
    args = parser.parse_args()
    agent_id = os.environ.get("AGW_E2E_AGENT_ID", "agent.gateway-e2e")
    model_id = os.environ.get("AGW_E2E_MODEL_ID", "echo-model")
    if not SAFE_ID.fullmatch(agent_id) or not SAFE_ID.fullmatch(model_id):
        raise SystemExit("Unsafe synthetic agent/model identifier")
    process, ready = _start_fixture(args.cloud_root.resolve(), agent_id, model_id)
    try:
        asyncio.run(_exercise(ready))
    finally:
        _stop(process)
    print(
        "Synthetic HTTP E2E passed: history import and deduplication, start, resume, schedule, cancel, approval, expiry and session receipts"
    )


if __name__ == "__main__":
    main()
