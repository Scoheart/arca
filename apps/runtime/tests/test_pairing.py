"""Exercise the Rust pairing reply and QR projection using synthetic loopback data."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from agw.config import BINARY
from agw.pairing import PAIR_URL, pairing_qr, pairing_url
from agw.service import Service

BASE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "agw_transport_smoke", BASE / "transport/tests/smoke.py"
)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class PairingFormat(unittest.TestCase):
    def test_opaque_value_round_trip(self):
        value = "test+/%2F=? &中文#"
        link = pairing_url(value)
        self.assertTrue(link.startswith("https://chatgpt.com/codex/pair?pairing_code="))
        self.assertEqual(parse_qsl(urlsplit(link).query), [("pairing_code", value)])
        self.assertEqual(pairing_url(link), link)

    def test_no_unsafe_link_or_ambiguous_codes(self):
        for invalid in (
            "",
            None,
            42,
            " ",
            "a\nb",
            "http://chatgpt.com/codex/pair?pairing_code=test",
            "https://chatgpt.com@invalid.example/codex/pair?pairing_code=test",
            "https://chatgpt.com/elsewhere?pairing_code=test",
            PAIR_URL + "?pairing_code=",
            PAIR_URL + "?pairing_code=test&pairing_code=other",
            PAIR_URL + "?pairing_code=test#fragment",
            PAIR_URL + "?pairing_code=%0A",
            PAIR_URL + "?pairing_code=%xx",
            PAIR_URL + "?manual_pairing_code=test",
            "https://[invalid.example",
        ):
            with self.assertRaises(ValueError) as error:
                pairing_url(invalid)
            self.assertEqual(str(error.exception), "Invalid Codex pairing response")

    def test_reject_expired_or_missing_full_code(self):
        with patch("agw.pairing.time.time", return_value=100):
            for expiry in (None, "101", 99, 100, True):
                with self.assertRaises(ValueError):
                    pairing_qr({"pairingCode": "test", "expiresAt": expiry})
            with self.assertRaises(ValueError):
                pairing_qr({"manualPairingCode": "manual-only", "expiresAt": 101})


class Relay(smoke.Relay):
    def do_POST(self):
        if self.path != smoke.BASE + "/pair":
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        if body.get("manual_code") is not True:
            self.send_error(400)
            return
        payload = json.dumps(
            {
                "pairing_code": "synthetic-test-only",
                "manual_pairing_code": "synthetic-manual-only",
                "server_id": "mock-server",
                "environment_id": "mock-env",
                "expires_at": "2099-01-01T00:00:00Z",
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@unittest.skipUnless(BINARY.is_file(), "Build the local Rust transport first")
class PairingSmoke(unittest.IsolatedAsyncioTestCase):
    async def test_pair_view_from_mock_transport(self):
        server = smoke.http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="agw-pair-test-") as temp:
                service = Service(SimpleNamespace(profiles={"mock": None}))
                service.transport.on_event = lambda _: None
                env = {
                    "HOME": temp,
                    "CODEX_HOME": temp,
                    "AGW_ALLOW_MOCK": "1",
                    "NO_PROXY": "127.0.0.1,localhost",
                    "PATH": os.environ.get("PATH", ""),
                }
                with patch("agw.service.HOME", Path(temp)):
                    await service.transport.start(env)
                try:
                    await service.transport.call(
                        "mockStart",
                        "mock",
                        name="Mock",
                        dir=temp + "/state",
                        port=server.server_port,
                    )
                    service.hosts["mock"] = object()
                    for _ in range(100):
                        status = await service.transport.call("status", "mock")
                        if status["status"] == "connected":
                            break
                        await asyncio.sleep(0.1)
                    else:
                        self.fail("Mock transport did not connect")
                    pair = await service.control({"op": "pair", "host": "mock"})
                    self.assertTrue(pair["pairingCode"] == "synthetic-test-only")
                    view = await service.control({"op": "pairView", "host": "mock"})
                    self.assertTrue(view["expiresAt"] == pair["expiresAt"])
                    qr = view["qr"]
                    self.assertTrue(
                        len(qr) > 20 and all(len(row) == len(qr) for row in qr)
                    )
                    self.assertNotIn("pairingCode", view)
                finally:
                    await service.transport.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
