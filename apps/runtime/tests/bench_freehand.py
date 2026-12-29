"""Measure the native Freehand path against a synthetic, local TLS SSE server.

Run with .venv/bin/python -B tests/bench_freehand.py [--source PROJECT] [--rounds 3].
No gateway configuration, account credentials, or external service is used.
"""

import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


async def benchmark(source, rounds, priority, freehand):
    with tempfile.TemporaryDirectory(prefix="freehand-bench-") as directory:
        root = Path(directory).resolve()
        os.environ["AGW_HOME"] = str(root / "gateway")
        sys.path.insert(0, str(source))
        from agw import native
        from agw.backend import Context
        from agw.config import Profile, sandbox

        command = freehand or shutil.which("freehand")
        if not command or not Path("/usr/bin/sandbox-exec").exists():
            raise RuntimeError("Freehand and macOS sandbox are required")
        certificate, key = root / "cert.pem", root / "key.pem"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(certificate),
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(certificate, key)
        requests = []
        handlers = set()

        async def serve(reader, writer):
            handlers.add(asyncio.current_task())
            try:
                header = await reader.readuntil(b"\r\n\r\n")
                length = next(
                    int(line.split(b":", 1)[1])
                    for line in header.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                )
                await reader.readexactly(length)
                requests.append(time.monotonic_ns())
                item = {
                    "id": "msg_test",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Synthetic reply.",
                            "annotations": [],
                        }
                    ],
                }
                events = [
                    {"type": "response.output_text.delta", "delta": "Synthetic reply."},
                    {
                        "type": "response.output_item.done",
                        "output_index": 0,
                        "item": item,
                    },
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_test",
                            "status": "completed",
                            "output": [item],
                            "usage": {
                                "input_tokens": 1,
                                "output_tokens": 1,
                                "total_tokens": 2,
                            },
                        },
                    },
                ]
                body = (
                    "".join("data: " + json.dumps(e) + "\n\n" for e in events)
                    + "data: [DONE]\n\n"
                ).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                    + body
                )
                await writer.drain()
            finally:
                writer.close()
                with contextlib.suppress(ConnectionError, ssl.SSLError):
                    await writer.wait_closed()
                handlers.discard(asyncio.current_task())

        server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=tls)
        port = server.sockets[0].getsockname()[1]
        try:
            with contextlib.nullcontext():
                for number in range(rounds):
                    for background in (
                        (False, True)
                        if priority == "both"
                        else (priority == "background",)
                    ):
                        run = root / f"run-{number}-{int(background)}"
                        home, cwd, state = (run / x for x in ("home", "cwd", "state"))
                        for path in (home, cwd, state, home / "tmp"):
                            path.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(certificate, home / "cert.pem")
                        profile = Profile(
                            "alpha",
                            "freehand",
                            "synthetic",
                            command,
                            cwd,
                            ("openai/gpt-6-luna",),
                            {},
                        )
                        prefix = sandbox(profile, state, home, None)
                        policy = (
                            prefix[2]
                            + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))'
                        )
                        prefix = (
                            *(("/usr/sbin/taskpolicy", "-b") if background else ()),
                            prefix[0],
                            prefix[1],
                            policy,
                        )
                        env = {
                            "HOME": str(home),
                            "TMPDIR": str(home / "tmp"),
                            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/sbin:/sbin",
                            "LANG": "en_US.UTF-8",
                            "NO_PROXY": "localhost,127.0.0.1",
                            "XDG_CONFIG_HOME": str(home / "config"),
                            "XDG_CACHE_HOME": str(home / "cache"),
                            "XDG_DATA_HOME": str(home / "data"),
                            "XDG_STATE_HOME": str(home / "state"),
                            "SSL_CERT_FILE": str(home / "cert.pem"),
                        }
                        context = Context(
                            "freehand",
                            cwd,
                            state,
                            command,
                            env,
                            "openai/gpt-6-luna",
                            options={
                                "provider": "openai-responses",
                                "api_base": f"https://127.0.0.1:{port}/v1",
                            },
                            prefix=prefix,
                        )
                        backend = native.Freehand(context)
                        try:
                            for turn in (1, 2):
                                stamps = {}
                                before = len(requests)
                                start = time.monotonic_ns()

                                async def emit(event):
                                    kind = event.get("type")
                                    stage = (
                                        event.get("stage") if kind == "timing" else None
                                    )
                                    if stage:
                                        stamps.setdefault(stage, time.monotonic_ns())
                                    elif kind == "text":
                                        stamps.setdefault(
                                            "first_text", time.monotonic_ns()
                                        )

                                async def deny(_):
                                    return False

                                await asyncio.wait_for(
                                    backend.run("Synthetic test.", emit, deny), 120
                                )
                                end = time.monotonic_ns()
                                if (
                                    len(requests) != before + 1
                                    or "first_text" not in stamps
                                ):
                                    raise RuntimeError("Unexpected synthetic response")
                                ms = lambda value: round((value - start) / 1_000_000, 1)
                                print(
                                    json.dumps(
                                        {
                                            "round": number + 1,
                                            "priority": "background"
                                            if background
                                            else "normal",
                                            "turn": turn,
                                            "ready_ms": ms(stamps["worker/ready"]),
                                            "request_ms": ms(stamps["model/request"]),
                                            "server_ms": ms(requests[-1]),
                                            "headers_ms": ms(stamps["model/headers"]),
                                            "first_text_ms": ms(stamps["first_text"]),
                                            "complete_ms": ms(end),
                                        }
                                    ),
                                    flush=True,
                                )
                        finally:
                            await backend.close()
        finally:
            server.close()
            await server.wait_closed()
            if handlers:
                await asyncio.gather(*handlers, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument(
        "--priority", choices=("both", "normal", "background"), default="both"
    )
    parser.add_argument(
        "--freehand", type=Path, help="Absolute path to the Freehand executable"
    )
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")

    async def run():
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        try:
            await benchmark(
                args.source.resolve(),
                args.rounds,
                args.priority,
                str(args.freehand.absolute()) if args.freehand else None,
            )
        finally:
            loop.remove_signal_handler(signal.SIGTERM)

    asyncio.run(run())


if __name__ == "__main__":
    main()
