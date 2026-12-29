"""Offline TLS integration for the bound Freehand transport."""
import http.client
import importlib.util
import json
import os
import select
import socket
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

try:
    from freehand.runtime import providers
except ImportError:
    providers = None

WORKER = Path(__file__).resolve().parents[1] / "agw/freehand_worker.py"
spec = importlib.util.spec_from_file_location("freehand_worker_test", WORKER)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class Agent:
    user_agent = "synthetic"
    def __init__(self):
        self.cfg = {}
    def _set_abort(self, callback):
        self.abort = callback
    def _on_stream(self, *_):
        pass


class LeaseTests(unittest.TestCase):
    def test_late_abort_cannot_touch_released_socket(self):
        class Tracker:
            def track(self, sock):
                return sock
        class Sock:
            def shutdown(self, how):
                raise AssertionError("released socket was aborted")
        lease = worker._SocketLease(Tracker())
        lease.track(Sock())
        self.assertTrue(lease.revoke())
        lease.shutdown(2)


@unittest.skipIf(providers is None, "Freehand integration requires its installed interpreter")
class KeepAliveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.cert, key = root / "cert.pem", root / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", str(key), "-out", str(cls.cert), "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.accepts = 0
        cls.requests = []
        cls.waiting = threading.Event()
        cls.release = threading.Event()
        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                # The cancellation and truncation tests deliberately cut sockets.
                pass
            def get_request(self):
                sock, addr = super().get_request()
                cls.accepts += 1
                return sock, addr
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args):
                pass
            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                cls.requests.append((self.path, self.headers.get("Authorization"), raw))
                mode = json.loads(raw).get("mode") or ""
                if mode == "wait":
                    cls.waiting.set()
                    cls.release.wait(3)
                if mode == "error":
                    self.send_response(429)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                if mode == "truncate":
                    self.send_response(200)
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    self.wfile.write(b"short")
                    self.close_connection = True
                    return
                if mode in ("chunked", "badchunk"):
                    self.send_response(200)
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self.wfile.write(b"2\r\n{}\r\n")
                    if mode == "chunked":
                        self.wfile.write(b"0\r\n\r\n")
                    else:
                        self.close_connection = True
                    return
                if mode.startswith("sse-"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    body = (b'data: [DONE]\n\n' if "chat" in mode else
                            b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n')
                    self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                    self.wfile.flush()
                    if "slow" in mode:
                        time.sleep(0.3)
                    if "bad" in mode:
                        self.close_connection = True
                        return
                    try:
                        if "extra" in mode:
                            self.wfile.write(b"1\r\nx\r\n")
                        if "partial" in mode:
                            self.wfile.write(b"0\r\n")
                            self.close_connection = True
                            return
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        self.close_connection = True
                    return
                body = b'data: {"ok":true}\n\n' if b'"stream": true' in raw else b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                if mode == "close":
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(body)
        cls.server = Server(("127.0.0.1", 0), Handler)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cls.cert, key)
        cls.server.socket = tls.wrap_socket(cls.server.socket, server_side=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def test_bound_requests_reuse_complete_responses(self):
        base = f"https://127.0.0.1:{self.server.server_port}/v1"
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(self.cert), "no_proxy": "127.0.0.1"}):
            original = providers._abortable_opener
            try:
                worker.bind_chat_key({"provider": "openai-responses", "api_base": base, "model": "test"}, "fake")
                before = self.accepts
                for stream in (False, True, False, True):
                    value = providers._post(Agent(), base + "/responses", {},
                                            {"model": "test", "stream": stream},
                                            lambda response: response.read())
                    self.assertEqual(value, b'data: {"ok":true}\n\n' if stream else {"ok": True})
                self.assertEqual(self.accepts - before, 1)
            finally:
                providers._abortable_opener = original

    def test_failures_and_identity_do_not_reuse(self):
        base = f"https://127.0.0.1:{self.server.server_port}/v1"
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(self.cert), "no_proxy": "127.0.0.1"}):
            original = providers._abortable_opener
            try:
                binding = {"provider": "openai-responses", "api_base": base, "model": "test"}
                worker.bind_chat_key(binding, "first")
                def send(mode=""):
                    return providers._post(Agent(), base + "/responses", {},
                                           {"model": "test", "mode": mode}, lambda r: r.read())
                for mode in ("close", "truncate", "error"):
                    before = self.accepts
                    if mode == "truncate":
                        with self.assertRaises(http.client.IncompleteRead):
                            send(mode)
                    elif mode == "error":
                        with self.assertRaises(providers.HTTPStatusError):
                            send(mode)
                    else:
                        send(mode)
                    after_failure = self.accepts
                    send()
                    self.assertEqual(self.accepts - after_failure, 1)
                before = self.accepts
                worker.bind_chat_key(binding, "second")
                send()
                self.assertEqual(self.accepts - before, 1)
                self.assertEqual(self.requests[-1][1], "Bearer second")
            finally:
                providers._abortable_opener = original

    def test_connect_proxy(self):
        target = self.server.server_port
        tunnels = []
        class Tunnel(socketserver.BaseRequestHandler):
            def handle(self):
                header = b""
                while not header.endswith(b"\r\n\r\n"):
                    header += self.request.recv(1)
                if not header.startswith(f"CONNECT 127.0.0.1:{target} ".encode()):
                    return
                tunnels.append(True)
                with socket.create_connection(("127.0.0.1", target)) as upstream:
                    self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    while True:
                        ready = select.select([self.request, upstream], [], [], 3)[0]
                        if not ready:
                            return
                        for source in ready:
                            data = source.recv(65536)
                            if not data:
                                return
                            (upstream if source is self.request else self.request).sendall(data)
        class Proxy(socketserver.ThreadingTCPServer):
            daemon_threads = True
        with Proxy(("127.0.0.1", 0), Tunnel) as proxy:
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            original = providers._abortable_opener
            try:
                env = {"SSL_CERT_FILE": str(self.cert), "https_proxy": f"http://127.0.0.1:{proxy.server_address[1]}"}
                with patch.dict(os.environ, env, clear=True):
                    base = f"https://127.0.0.1:{target}/v1"
                    worker.bind_chat_key({"provider": "openai-responses", "api_base": base, "model": "test"}, "fake")
                    before = self.accepts
                    for _ in range(2):
                        providers._post(Agent(), base + "/responses", {}, {"model": "test"}, lambda r: r.read())
                    self.assertEqual(self.accepts - before, 1)
                    self.assertEqual(len(tunnels), 1)
            finally:
                providers._abortable_opener = original
                proxy.shutdown()

    def test_partial_cancel_and_concurrent_calls(self):
        base = f"https://127.0.0.1:{self.server.server_port}/v1"
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(self.cert), "no_proxy": "127.0.0.1"}):
            original = providers._abortable_opener
            try:
                worker.bind_chat_key({"provider": "openai-responses", "api_base": base, "model": "test"}, "fake")
                def send(agent=None, mode="", reader=None):
                    return providers._post(agent or Agent(), base + "/responses", {},
                                           {"model": "test", "mode": mode, "stream": reader is not None},
                                           reader or (lambda r: r.read()))
                send(reader=lambda r: r.read(1))
                before = self.accepts
                send()
                self.assertEqual(self.accepts - before, 1)
                self.waiting.clear()
                self.release.clear()
                agent = Agent()
                with ThreadPoolExecutor(max_workers=4) as executor:
                    future = executor.submit(send, agent, "wait")
                    self.assertTrue(self.waiting.wait(2))
                    agent.abort()
                    self.release.set()
                    with self.assertRaises((OSError, http.client.HTTPException)):
                        future.result(timeout=3)
                    results = list(executor.map(lambda _: send(), range(8)))
                    self.assertEqual(results, [{"ok": True}] * 8)
                with self.assertRaises(ValueError):
                    providers._post(Agent(), base + "/responses", {},
                                    {"model": "other"}, lambda r: r.read())
                with self.assertRaises(ValueError):
                    providers._post(Agent(), base + "/other", {},
                                    {"model": "test"}, lambda r: r.read())
            finally:
                self.release.set()
                providers._abortable_opener = original

    def test_chunked_close_and_authorization(self):
        base = f"https://127.0.0.1:{self.server.server_port}/v1"
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(self.cert), "no_proxy": "127.0.0.1"}):
            original = providers._abortable_opener
            try:
                worker.bind_chat_key({"provider": "openai-responses", "api_base": base, "model": "test"}, "fake")
                def send(mode, reader):
                    return providers._post(Agent(), base + "/responses",
                                           {"Authorization": "Bearer wrong"},
                                           {"model": "test", "mode": mode, "stream": True}, reader)
                held = []
                def read(response):
                    held.append(response)
                    return response.read()
                self.assertEqual(send("chunked", read), b"{}")
                self.assertEqual(self.requests[-1][1], "Bearer fake")
                before = self.accepts
                def read_next(response):
                    held[0].close()
                    return response.read()
                self.assertEqual(send("chunked", read_next), b"{}")
                self.assertEqual(self.accepts, before)
                with self.assertRaises(http.client.IncompleteRead):
                    send("badchunk", read)
                before = self.accepts
                send("chunked", read)
                self.assertEqual(self.accepts - before, 1)
            finally:
                providers._abortable_opener = original

    def test_real_sse_parsers_and_delayed_termination(self):
        base = f"https://127.0.0.1:{self.server.server_port}/v1"
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(self.cert), "no_proxy": "127.0.0.1"}):
            original = providers._abortable_opener
            try:
                for chat in (False, True):
                    provider = "openai-chat" if chat else "openai-responses"
                    path = "/chat/completions" if chat else "/responses"
                    worker.bind_chat_key({"provider": provider, "api_base": base, "model": "test"}, "fake")
                    def send(mode, chat=chat, path=path):
                        agent = Agent()
                        reader = (lambda r: providers.Chat().read_stream(r, agent)) if chat else providers.read_stream
                        return providers._post(agent, base + path, {},
                                               {"model": "test", "stream": True, "mode": mode}, reader)
                    before = self.accepts
                    send("sse-chat" if chat else "sse-response")
                    send("sse-chat" if chat else "sse-response")
                    self.assertEqual(self.accepts - before, 1)
                    prefix = "sse-chat" if chat else "sse"
                    for mode in (f"{prefix}-slow", f"{prefix}-bad", f"{prefix}-extra", f"{prefix}-partial"):
                        start = time.monotonic()
                        send(mode)
                        self.assertLess(time.monotonic() - start, 0.2)
                        before = self.accepts
                        send("sse-chat" if chat else "sse-response")
                        self.assertEqual(self.accepts - before, 1)
            finally:
                providers._abortable_opener = original
