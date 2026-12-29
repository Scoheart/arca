#!/usr/bin/env python3
"""Synthetic loopback relay test. No login, pairing, or external network."""

import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time

BASE = "/backend-api/wham/remote/control/server"
received = threading.Event()


def frame(value):
    data = json.dumps(value).encode()
    n = len(data)
    return (
        bytes([0x81, n]) + data
        if n < 126
        else bytes([0x81, 126]) + struct.pack("!H", n) + data
    )


def read_exact(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise EOFError
    return data


class Relay(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != BASE + "/enroll":
            self.send_error(404)
            return
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.dumps(
            {
                "server_id": "mock-server",
                "environment_id": "mock-env",
                "remote_control_token": "mock-only",
                "expires_at": "2099-01-01T00:00:00Z",
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != BASE or self.headers.get("Upgrade", "").lower() != "websocket":
            self.send_error(404)
            return
        accept = base64.b64encode(
            hashlib.sha1(
                (
                    self.headers["Sec-WebSocket-Key"]
                    + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                ).encode()
            ).digest()
        ).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.write(
            frame(
                {
                    "type": "client_message",
                    "client_id": "mock-client",
                    "seq_id": 1,
                    "message": {
                        "id": 1,
                        "method": "initialize",
                        "params": {"test": True},
                    },
                }
            )
        )
        self.wfile.flush()
        try:
            while True:
                a, b = read_exact(self.rfile, 2)
                n = b & 127
                if n == 126:
                    n = struct.unpack("!H", read_exact(self.rfile, 2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", read_exact(self.rfile, 8))[0]
                mask = read_exact(self.rfile, 4) if b & 128 else b""
                data = read_exact(self.rfile, n)
                if mask:
                    data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
                if a & 15 == 8:
                    break
                if a & 15 == 1:
                    msg = json.loads(data)
                    if msg.get("type") == "server_message":
                        if msg.get("message") == {
                            "id": 1,
                            "result": {"custom": ["raw", 42]},
                        }:
                            received.set()
        except (EOFError, OSError, ValueError):
            pass


def run(binary):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="agw-transport-test-") as temp:
            env = {
                "HOME": temp,
                "CODEX_HOME": temp,
                "AGW_ALLOW_MOCK": "1",
                "NO_PROXY": "127.0.0.1,localhost",
                "PATH": os.environ.get("PATH", ""),
            }
            p = subprocess.Popen(
                [binary],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                text=True,
                bufsize=1,
            )

            def send(obj):
                p.stdin.write(json.dumps(obj) + "\n")
                p.stdin.flush()

            try:
                send(
                    {
                        "op": "mockStart",
                        "id": "start",
                        "host": "test",
                        "name": "Mock",
                        "dir": temp + "/state",
                        "port": server.server_port,
                    }
                )
                deadline = time.monotonic() + 30
                replied = opened = sent = False
                while time.monotonic() < deadline:
                    if replied and opened and sent and received.is_set():
                        break
                    if not select.select([p.stdout], [], [], 0.5)[0]:
                        if p.poll() is not None:
                            break
                        continue
                    line = p.stdout.readline()
                    if not line:
                        break
                    event = json.loads(line)
                    if event["op"] == "reply" and event["id"] == "start":
                        assert "result" in event
                        replied = True
                    elif event["op"] == "open":
                        opened = True
                    elif event["op"] == "message":
                        assert event["message"]["method"] == "initialize"
                        send(
                            {
                                "op": "send",
                                "id": "send",
                                "host": "test",
                                "connection": event["connection"],
                                "message": {"id": 1, "result": {"custom": ["raw", 42]}},
                            }
                        )
                        sent = True
                    if replied and opened and sent and received.is_set():
                        break
                assert replied and opened and sent and received.is_set(), (
                    "loopback did not complete"
                )
                send({"op": "stop", "id": "stop", "host": "test"})
                p.stdin.close()
                assert p.wait(timeout=8) == 0
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run(str(Path(sys.argv[1]).resolve()))
    print("transport loopback smoke passed")
