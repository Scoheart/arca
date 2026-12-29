#!/usr/bin/env python3
"""Synthetic Host-to-client streaming benchmark. No native CLI or network."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

CURRENT = Path(__file__).resolve().parents[1]
FRAGMENTS = [f"{i:03d}|" for i in range(100)]


async def child(source):
    sys.path.insert(0, str(source))
    from agw import config

    # The baseline snapshot contains Python sources only. Use the same
    # compatibility-version asset for both implementations.
    config.BASE = CURRENT
    from agw import engine
    from agw.backend import Backend
    from types import SimpleNamespace

    class Worker(Backend):
        def __init__(self, ctx):
            super().__init__(ctx)
            self.prepared = False
            self.prepares = 0

        async def prepare(self, emit):
            if not self.prepared:
                self.prepares += 1
                await asyncio.sleep(0.040)
                self.prepared = True

        async def run(self, prompt, emit, approve):
            await self.prepare(emit)
            for fragment in FRAGMENTS:
                await emit({"type": "text", "delta": fragment})

    class SlowConnection:
        def __init__(self):
            self.measure = False
            self.events = []
            self.first = None
            self.completed = None
            self.done = asyncio.Event()

        async def __call__(self, message):
            method = message.get("method")
            if not self.measure or not method:
                return
            await asyncio.sleep(0.010)
            self.events.append(message)
            if method == "item/agentMessage/delta" and self.first is None:
                self.first = time.perf_counter()
            if method == "turn/completed":
                self.completed = time.perf_counter()
                self.done.set()

    project = Path(os.environ["HOME"]).resolve() / "project"
    project.mkdir()
    profile = config.Profile("echo", "echo", "Synthetic", "", project, ("",), {})
    host = engine.Host(
        SimpleNamespace(profiles={"echo": profile}, limit=2, approval=1, idle=60),
        profile,
        "bench",
        {},
        Worker,
    )
    conn = SlowConnection()
    try:
        result = await host.request(conn, "thread/start", {})
        key = result["thread"]["id"]
        conn.measure = True
        started = time.perf_counter()
        await host.handle(
            conn,
            {
                "id": 1,
                "method": "turn/start",
                "params": {
                    "threadId": key,
                    "clientUserMessageId": "synthetic",
                    "input": [{"type": "text", "text": "synthetic benchmark"}],
                },
            },
        )
        await asyncio.wait_for(conn.done.wait(), 15)
        async with asyncio.timeout(3):
            while key in host.active:
                await asyncio.sleep(0.001)
        methods = [e["method"] for e in conn.events]
        deltas = [
            e["params"]["delta"]
            for e in conn.events
            if e["method"] == "item/agentMessage/delta"
        ]
        assert "".join(deltas) == "".join(FRAGMENTS)
        assert deltas[0] == FRAGMENTS[0]
        assert methods.count("turn/started") == methods.count("turn/completed") == 1
        assert methods.index("turn/started") < methods.index("item/agentMessage/delta")
        assert methods.index("item/agentMessage/delta") < methods.index(
            "turn/completed"
        )
        assert host.store.turns(key)[-1]["status"] == "completed"
        assert host.engines[key].prepares == 1
        return {
            "first_ms": round((conn.first - started) * 1000, 1),
            "complete_ms": round((conn.completed - started) * 1000, 1),
            "notifications": len(methods),
            "delta_sends": len(deltas),
        }
    finally:
        await host.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, help="Previous gateway source directory"
    )
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        print(json.dumps(asyncio.run(child(args.child.resolve()))))
        return
    if not args.baseline:
        parser.error("--baseline is required")
    baseline = args.baseline.resolve()
    if not (baseline / "agw/turn.py").is_file():
        parser.error("baseline source unavailable")
    results = {"baseline": [], "current": []}
    for iteration in range(3):
        # Alternate order to reduce systematic warm-cache effects.
        order = [("baseline", baseline), ("current", CURRENT)]
        if iteration % 2:
            order.reverse()
        for label, source in order:
            with tempfile.TemporaryDirectory(prefix="agw-stream-bench-") as home:
                env = {
                    "HOME": home,
                    "AGW_HOME": home + "/gateway",
                    "CODEX_HOME": home + "/codex",
                    "TMPDIR": home,
                    "PATH": os.environ.get("PATH", os.defpath),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "HTTP_PROXY": "http://127.0.0.1:9",
                    "HTTPS_PROXY": "http://127.0.0.1:9",
                    "ALL_PROXY": "http://127.0.0.1:9",
                    "NO_PROXY": "localhost,127.0.0.1,::1",
                }
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        str(Path(__file__).resolve()),
                        "--child",
                        str(source),
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
                if proc.returncode:
                    raise RuntimeError(f"{label} synthetic benchmark failed")
                results[label].append(json.loads(proc.stdout))
    for label, rows in results.items():
        medians = {key: statistics.median(r[key] for r in rows) for key in rows[0]}
        print(label, json.dumps({"runs": rows, "median": medians}))


if __name__ == "__main__":
    main()
