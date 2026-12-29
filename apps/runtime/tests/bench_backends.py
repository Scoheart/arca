"""Local-only gateway and native-worker benchmark. See --help for invocation."""

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch


class BenchFailure(RuntimeError):
    """A fixed, non-sensitive failure classification."""

    def __init__(self, category):
        super().__init__(category)
        self.category = category


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", required=True, type=Path, help="gateway source root"
    )
    parser.add_argument("--mode", choices=("mock", "native"), default="mock")
    parser.add_argument("--backend", default="all")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--legacy-background", action="store_true")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    source = args.source.resolve()
    shadow = None
    if not (source / "transport/COMPAT_VERSION").is_file():
        # Snapshots contain source only. Keep them untouched and reuse the
        # installed runtime assets through links in a disposable source tree.
        shadow = tempfile.TemporaryDirectory(prefix="agw-bench-source-")
        staged = Path(shadow.name).resolve()
        current = Path(__file__).resolve().parents[1]
        for name in ("agw", "sdk"):
            shutil.copytree(source / name, staged / name, symlinks=True)
        (staged / "transport").symlink_to(
            current / "transport", target_is_directory=True
        )
        modules = current / "sdk/node_modules"
        if modules.is_dir() and not (staged / "sdk/node_modules").exists():
            (staged / "sdk/node_modules").symlink_to(modules, target_is_directory=True)
        source = staged
    sys.path.insert(0, str(source))
    from agw import catalog, config, engine

    if not Path(config.__file__).resolve().is_relative_to(source):
        raise RuntimeError("Unexpected gateway source")

    kinds = (
        [k for k in catalog.ADAPTERS if k != "echo"]
        if args.backend == "all"
        else [args.backend]
    )
    if any(k not in catalog.ADAPTERS or k == "echo" for k in kinds):
        parser.error("unknown backend")
    if args.mode == "native" and any(
        k not in ("opencode", "kilo", "pi") for k in kinds
    ):
        parser.error("native mode supports opencode, kilo and pi")
    try:
        failures = asyncio.run(run(args, kinds, config, engine, catalog))
    finally:
        if shadow:
            shadow.cleanup()
    if failures:
        raise SystemExit(1)


class Client:
    def __init__(self, host):
        self.host = host
        self.replies = {}
        self.sequence = 0
        self.first = None
        self.done = None
        self.started = 0
        self.first_ms = None
        self.text = []

    async def __call__(self, message):
        if "id" in message:
            self.replies[message["id"]] = message
        method = message.get("method")
        if method == "item/agentMessage/delta":
            if self.first_ms is None:
                self.first_ms = (time.perf_counter_ns() - self.started) / 1e6
            self.text.append(message["params"]["delta"])
        elif method == "turn/completed" and self.done:
            self.done.set()

    async def rpc(self, method, **params):
        self.sequence += 1
        ident = self.sequence
        await self.host.handle(self, {"id": ident, "method": method, "params": params})
        reply = self.replies.pop(ident)
        if "error" in reply:
            raise RuntimeError("RPC rejected")
        return reply["result"]

    async def turn(self, key, marker):
        self.done = asyncio.Event()
        self.first_ms = None
        self.text.clear()
        self.started = time.perf_counter_ns()
        await self.rpc(
            "turn/start",
            threadId=key,
            clientUserMessageId=marker,
            input=[{"type": "text", "text": marker}],
        )
        await asyncio.wait_for(self.done.wait(), 120)
        total = (time.perf_counter_ns() - self.started) / 1e6
        if self.first_ms is None or not "".join(self.text).strip():
            raise RuntimeError("No assistant text")
        if self.host.store.turns(key)[-1]["status"] != "completed":
            raise RuntimeError("Turn did not complete")
        return self.first_ms, total


async def run(args, kinds, config, engine, catalog):
    from agw.backend import Backend

    class MockWorker(Backend):
        async def run(self, prompt, emit, approve):
            await emit({"type": "session", "id": "synthetic-session"})
            await emit({"type": "text", "delta": "synthetic reply"})

    failed = 0
    with tempfile.TemporaryDirectory(prefix="agw-bench-") as td:
        base = Path(td).resolve()
        home = base / "home"
        home.mkdir()
        gateway = base / "gateway"
        with ExitStack() as stack:
            stack.enter_context(
                patch.dict(
                    os.environ,
                    {
                        "HOME": str(home),
                        "AGW_HOME": str(gateway),
                        "CODEX_HOME": str(base / "codex"),
                        "TMPDIR": str(base),
                        "PATH": os.environ["PATH"],
                        "NO_PROXY": "127.0.0.1,localhost",
                    },
                    clear=True,
                )
            )
            stack.enter_context(patch.object(config, "HOME", gateway))
            stack.enter_context(patch.object(engine, "HOME", gateway))
            if args.mode == "mock":
                stack.enter_context(patch.object(config, "sandbox", return_value=()))
            for kind in kinds:
                values = []
                failures = Counter()
                for iteration in range(args.rounds):
                    try:
                        result = await sample(
                            args,
                            kind,
                            iteration,
                            base,
                            home,
                            gateway,
                            config,
                            engine,
                            catalog,
                            MockWorker,
                        )
                        values.append(result)
                    except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                        category = (
                            exc.category
                            if isinstance(exc, BenchFailure)
                            else type(exc).__name__
                        )
                        failures[category] += 1
                failed += sum(failures.values())
                summary = {}
                for key in (
                    "setup_ms",
                    "first_text_ms",
                    "first_total_ms",
                    "resume_text_ms",
                    "resume_total_ms",
                    "first_ready_ms",
                    "resume_ready_ms",
                ):
                    items = sorted(v[key] for v in values if key in v)
                    if items:
                        summary[key] = {
                            "median": round(statistics.median(items), 2),
                            "p95": round(
                                items[
                                    min(
                                        len(items) - 1,
                                        (95 * len(items) + 99) // 100 - 1,
                                    )
                                ],
                                2,
                            ),
                        }
                print(
                    json.dumps(
                        {
                            "backend": kind,
                            "mode": args.mode,
                            "ok": len(values),
                            "failures": dict(failures),
                            "timings": summary,
                        }
                    ),
                    flush=True,
                )
    return failed


async def sample(
    args, kind, iteration, base, home, gateway, config, engine, catalog, mock_worker
):
    project = base / f"project-{kind}-{iteration}"
    project.mkdir()
    runner = None
    requests = []
    worker_failures = []
    readiness = []
    host = None
    try:
        options = {}
        model = ""
        command = "/synthetic" if args.mode == "mock" else shutil.which(kind)
        if not command:
            raise RuntimeError("Executable unavailable")
        if args.mode == "native":
            from aiohttp import web

            async def chat(request):
                body = await request.json()
                requests.append(
                    sum(m.get("role") == "user" for m in body.get("messages", []))
                )
                common = {
                    "id": "synthetic",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fake",
                }
                chunks = [
                    dict(
                        common,
                        choices=[
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "content": "synthetic reply",
                                },
                                "finish_reason": None,
                            }
                        ],
                    ),
                    dict(
                        common,
                        choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    ),
                ]
                return web.Response(
                    text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                    + "data: [DONE]\n\n",
                    content_type="text/event-stream",
                )

            app = web.Application()
            app.router.add_post("/v1/chat/completions", chat)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            model = "local-test/test" if kind == "pi" else "gateway/fake"
            if kind == "pi":
                path = gateway / "workers" / kind / ".pi/agent/models.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps(
                        {
                            "providers": {
                                "local-test": {
                                    "baseUrl": f"http://127.0.0.1:{port}/v1",
                                    "api": "openai-completions",
                                    "apiKey": "SYNTHETIC_API_KEY",
                                    "models": [
                                        {
                                            "id": "test",
                                            "name": "Test",
                                            "reasoning": False,
                                            "input": ["text"],
                                            "cost": {
                                                "input": 0,
                                                "output": 0,
                                                "cacheRead": 0,
                                                "cacheWrite": 0,
                                            },
                                            "contextWindow": 8192,
                                            "maxTokens": 256,
                                        }
                                    ],
                                }
                            }
                        }
                    )
                )
            else:
                options = {
                    "provider": "gateway",
                    "api_base": f"http://127.0.0.1:{port}/v1",
                    "api_key_env": "OPENAI_API_KEY",
                }
        profile = config.Profile(
            kind, kind, "Synthetic", command, project, (model,), options
        )

        def factory(ctx):
            if args.mode == "mock":
                return mock_worker(ctx)
            ctx.env["OPENAI_API_KEY"] = "synthetic-only"
            for key in list(ctx.env):
                if "proxy" in key.lower() and key != "NO_PROXY":
                    del ctx.env[key]
            ctx.env["NO_PROXY"] = "127.0.0.1,localhost"
            rules = (
                "\n(deny network-outbound)\n"
                f'(allow network-outbound (remote ip "localhost:{port}"))\n'
                '(deny mach-lookup (global-name "com.apple.SecurityServer") '
                '(global-name "com.apple.securityd") (global-name "com.apple.securityd.xpc"))\n'
                '(deny file-read* (subpath "/Library/Keychains"))'
            )
            ctx.prefix = (*ctx.prefix[:-1], ctx.prefix[-1] + rules)
            if args.legacy_background:
                ctx.prefix = ("/usr/sbin/taskpolicy", "-b", *ctx.prefix)
            worker = catalog.create(ctx)
            original_run = worker.run
            if hasattr(worker, "ready"):
                original_ready = worker.ready

                async def observed_ready(*args, **kwargs):
                    start = time.perf_counter_ns()
                    try:
                        return await original_ready(*args, **kwargs)
                    finally:
                        readiness.append(
                            round((time.perf_counter_ns() - start) / 1e6, 2)
                        )

                worker.ready = observed_ready

            async def observed_run(*args, **kwargs):
                try:
                    return await original_run(*args, **kwargs)
                except Exception as exc:
                    known = {
                        "Native service did not start": "native_readiness",
                        "Native service request failed": "native_request",
                        "Native service unavailable": "native_unavailable",
                    }
                    worker_failures.append(known.get(str(exc), type(exc).__name__))
                    raise

            worker.run = observed_run
            return worker

        begin = time.perf_counter_ns()
        host = engine.Host(
            SimpleNamespace(limit=2, approval=5, idle=60),
            profile,
            f"bench-{kind}-{iteration}",
            {},
            factory,
        )
        client = Client(host)
        from mobile_scenario import select_model

        selected = await select_model(client.rpc)
        thread = await client.rpc("thread/start", cwd=str(project), model=selected)
        key = thread["thread"]["id"]
        setup = (time.perf_counter_ns() - begin) / 1e6
        try:
            first, first_total = await client.turn(key, "first-marker")
        except RuntimeError:
            if worker_failures:
                raise BenchFailure(worker_failures[-1]) from None
            raise
        await host.release(key)
        resumed = await client.rpc("thread/resume", threadId=key)
        if len(resumed["thread"]["turns"]) != 1:
            raise RuntimeError("Resume history missing")
        try:
            second, second_total = await client.turn(key, "second-marker")
        except RuntimeError:
            if worker_failures:
                raise BenchFailure(worker_failures[-1]) from None
            raise
        if args.mode == "native" and (len(requests) != 2 or requests[-1] < 2):
            raise RuntimeError("Native conversation not resumed")
        result = dict(
            setup_ms=setup,
            first_text_ms=first,
            first_total_ms=first_total,
            resume_text_ms=second,
            resume_total_ms=second_total,
        )
        if readiness:
            result["first_ready_ms"] = readiness[0]
            result["resume_ready_ms"] = readiness[-1]
        return result
    finally:
        if host:
            await host.close()
        if runner:
            await runner.cleanup()


if __name__ == "__main__":
    main()
