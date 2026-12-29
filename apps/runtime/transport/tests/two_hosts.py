#!/usr/bin/env python3
"""Two isolated mock hosts, raw JSON response forwarding and independent stop."""

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

import smoke


class Counter:
    def __init__(self):
        self.count = 0
        self.lock = threading.Lock()

    def set(self):
        with self.lock:
            self.count += 1


def run(binary):
    smoke.received = Counter()
    server = smoke.http.server.ThreadingHTTPServer(("127.0.0.1", 0), smoke.Relay)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="agw-two-hosts-") as root:
            env = {
                "HOME": root,
                "CODEX_HOME": root,
                "AGW_ALLOW_MOCK": "1",
                "NO_PROXY": "127.0.0.1,localhost",
                "PATH": os.environ.get("PATH", ""),
            }
            p = subprocess.Popen(
                [binary],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=env,
                bufsize=1,
            )
            events = queue.Queue()

            def read():
                for line in p.stdout:
                    events.put(json.loads(line))

            threading.Thread(target=read, daemon=True).start()

            def send(value):
                p.stdin.write(json.dumps(value) + "\n")
                p.stdin.flush()

            try:
                for host in ("alpha", "beta"):
                    send(
                        {
                            "op": "mockStart",
                            "id": host,
                            "host": host,
                            "name": "Mock " + host,
                            "dir": root + "/state",
                            "port": server.server_port,
                        }
                    )
                replies, opened, messages = {}, set(), set()
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if (
                        len(replies) >= 2
                        and len(opened) == 2
                        and len(messages) == 2
                        and smoke.received.count >= 2
                    ):
                        break
                    try:
                        e = events.get(timeout=0.5)
                    except queue.Empty:
                        if p.poll() is not None:
                            break
                        continue
                    if e["op"] == "reply":
                        assert "result" in e, "mock start rejected"
                        if e["id"] in ("alpha", "beta"):
                            replies[e["host"]] = e["result"]
                    elif e["op"] == "open":
                        opened.add(e["host"])
                    elif e["op"] == "message":
                        assert e["message"]["method"] == "initialize"
                        messages.add(e["host"])
                        send(
                            {
                                "op": "send",
                                "id": "send-" + e["host"],
                                "host": e["host"],
                                "connection": e["connection"],
                                "message": {"id": 1, "result": {"custom": ["raw", 42]}},
                            }
                        )
                assert (
                    set(replies) == {"alpha", "beta"}
                    and len(opened) == 2
                    and smoke.received.count >= 2
                )
                assert (
                    replies["alpha"]["installationId"]
                    != replies["beta"]["installationId"]
                )
                assert replies["alpha"]["accountKey"] == replies["beta"]["accountKey"]
                assert replies["alpha"]["name"] != replies["beta"]["name"]
                for host in ("alpha", "beta"):
                    while time.monotonic() < deadline:
                        request_id = "ready-" + host
                        send({"op": "status", "id": request_id, "host": host})
                        while time.monotonic() < deadline:
                            e = events.get(timeout=2)
                            if e.get("id") == request_id:
                                break
                        if e["result"]["status"] == "connected":
                            break
                        time.sleep(0.1)
                    else:
                        raise AssertionError("host did not connect")
                send({"op": "stop", "id": "stop-alpha", "host": "alpha"})
                send({"op": "status", "id": "status-beta", "host": "beta"})
                while True:
                    e = events.get(timeout=5)
                    if e.get("id") == "status-beta":
                        assert e["result"]["status"] == "connected"
                        break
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
    print("two-host mock and raw forwarding passed")
