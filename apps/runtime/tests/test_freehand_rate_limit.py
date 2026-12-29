"""Freehand Responses integration with a loopback TLS server and synthetic keys."""

import asyncio
import contextlib
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agw import backend, config, native


@unittest.skipUnless(
    sys.platform == "darwin"
    and Path("/usr/bin/sandbox-exec").is_file()
    and shutil.which("freehand"),
    "macOS sandbox and Freehand required",
)
class FreehandRateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="freehand-rate-test-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        home, state, cwd = (root / part for part in ("home", "state", "workspace"))
        for path in (home, state, cwd):
            path.mkdir()
        cert, key = home / "cert.pem", home / "key.pem"
        subprocess.run(
            [
                "/usr/bin/openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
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
        tls.load_cert_chain(cert, key)
        self.requests = []
        self.responses = []
        self.events = []
        self.approvals = 0

        async def serve(reader, writer):
            try:
                header = await reader.readuntil(b"\r\n\r\n")
                size = next(
                    int(line.split(b":", 1)[1])
                    for line in header.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                )
                self.requests.append(json.loads(await reader.readexactly(size)))
                response = (
                    self.responses.pop(0) if self.responses else "rate_limit_error"
                )
                if response != "success":
                    if response == "credential_rate_limit":
                        error = {
                            "type": "invalid_request_error",
                            "message": "1Password service account rate limit reached. Retry after the 1Password quota resets.",
                        }
                        retry_after = 60
                    else:
                        error = {
                            "type": response,
                            "code": response,
                            "message": "private-test-sentinel",
                        }
                        retry_after = 1 if response == "rate_limit_error" else 60
                    body = json.dumps({"error": error}).encode()
                    headers = (
                        b"HTTP/1.1 429 Too Many Requests\r\n"
                        + f"Content-Type: application/json\r\nRetry-After: {retry_after}\r\n".encode()
                    )
                else:
                    answer = f"synthetic answer {len(self.requests)}"
                    reasoning = {
                        "type": "reasoning",
                        "id": "rs_test",
                        "summary": [],
                        "encrypted_content": "synthetic-opaque",
                    }
                    item = {
                        "id": "msg_test",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": answer, "annotations": []}
                        ],
                    }
                    events = [
                        {"type": "response.output_text.delta", "delta": answer},
                        {
                            "type": "response.output_item.done",
                            "output_index": 0,
                            "item": reasoning,
                        },
                        {
                            "type": "response.output_item.done",
                            "output_index": 1,
                            "item": item,
                        },
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp_test",
                                "status": "completed",
                                "output": [reasoning, item],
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
                    headers = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                writer.write(
                    headers
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                    + body
                )
                await writer.drain()
            finally:
                writer.close()
                with contextlib.suppress(ConnectionError, ssl.SSLError):
                    await writer.wait_closed()

        server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=tls)

        async def close_server():
            server.close()
            await server.wait_closed()

        self.addAsyncCleanup(close_server)
        port = server.sockets[0].getsockname()[1]
        command = shutil.which("freehand")
        profile = config.Profile(
            "freehand",
            "freehand",
            "Synthetic",
            command,
            cwd,
            ("openai/gpt-6-luna",),
            {},
        )
        self.enterContext(patch.object(config, "HOME", root / "gateway"))
        prefix = config.sandbox(profile, state, home, None)
        policy = (
            prefix[2]
            + f'\n(deny network-outbound)\n(allow network-outbound (remote ip "localhost:{port}"))'
        )
        ctx = backend.Context(
            "freehand",
            cwd,
            state,
            command,
            {
                "HOME": str(home),
                "TMPDIR": str(home),
                "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/sbin:/sbin",
                "NO_PROXY": "localhost,127.0.0.1",
                "SSL_CERT_FILE": str(cert),
            },
            "openai/gpt-6-luna",
            options={
                "provider": "openai-responses",
                "api_base": f"https://127.0.0.1:{port}/v1",
                "_effort": "medium",
            },
            prefix=(prefix[0], prefix[1], policy),
            workspace_root=cwd,
        )
        self.worker = native.Freehand(ctx)
        self.addAsyncCleanup(self.worker.close)

    async def send(self, prompt):
        async def emit(event):
            self.events.append(event)

        async def approve(_):
            self.approvals += 1
            return False

        await asyncio.wait_for(self.worker.run(prompt, emit, approve), 30)

    async def test_transient_limit_replays_history_without_duplicate_user_or_reply(
        self,
    ):
        self.responses[:] = ["success", "rate_limit_error", "success"]
        await self.send("first synthetic marker")
        session = self.worker.sid
        await self.send("second synthetic marker")
        self.assertTrue(session and self.worker.sid == session)
        self.assertEqual(len(self.requests), 3)
        first, limited, replay = self.requests
        self.assertTrue(limited["input"] == replay["input"])
        items = replay["input"]
        text = json.dumps(items)
        self.assertEqual(text.count("first synthetic marker"), 1)
        self.assertEqual(text.count("second synthetic marker"), 1)
        self.assertEqual(text.count("synthetic answer 1"), 1)
        self.assertTrue(
            any(x.get("encrypted_content") == "synthetic-opaque" for x in items)
        )
        self.assertTrue(
            all(
                "id" not in x
                for x in items
                if x.get("type") in ("message", "reasoning")
            )
        )
        self.assertTrue(
            all(r["reasoning"]["effort"] == "medium" for r in (first, limited, replay))
        )
        deltas = "".join(
            e.get("delta", "") for e in self.events if e.get("type") == "text"
        )
        self.assertTrue(deltas == "synthetic answer 1synthetic answer 3")
        self.assertEqual(self.approvals, 0)
        self.assertFalse(
            any(e.get("type", "").startswith("tool_") for e in self.events)
        )

    async def test_hard_quota_never_retries_even_with_retry_after(self):
        self.responses[:] = ["insufficient_quota"]
        with self.assertRaises(RuntimeError) as caught:
            await self.send("synthetic quota test")
        self.assertIsInstance(caught.exception, backend.ModelRequestError)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(getattr(caught.exception, "status", None), 429)
        self.assertEqual(getattr(caught.exception, "reason", None), "quota")
        self.assertNotIn("private-test-sentinel", str(caught.exception))
        self.assertEqual(self.approvals, 0)

    async def test_gateway_credential_limit_never_retries(self):
        self.responses[:] = ["credential_rate_limit"]
        with self.assertRaises(RuntimeError) as caught:
            await self.send("synthetic credential limit")
        self.assertIsInstance(caught.exception, backend.ModelRequestError)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(getattr(caught.exception, "status", None), 429)
        self.assertEqual(
            getattr(caught.exception, "reason", None), "credential_rate_limit"
        )
        self.assertEqual(getattr(caught.exception, "retry_after", None), 60)
        self.assertNotIn("1Password", str(caught.exception))
        self.assertEqual(self.approvals, 0)

    async def test_repeated_transient_limits_are_bounded(self):
        self.responses[:] = ["rate_limit_error"] * 20
        with self.assertRaises(RuntimeError) as caught:
            await self.send("synthetic repeated limit test")
        self.assertIsInstance(caught.exception, backend.ModelRequestError)
        self.assertGreater(len(self.requests), 1)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(getattr(caught.exception, "status", None), 429)
        self.assertNotIn("private-test-sentinel", str(caught.exception))
        self.assertEqual(self.approvals, 0)
