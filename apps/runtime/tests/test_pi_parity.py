"""Fixed Pi App Server surface and focused behavior not covered by 0.177.4."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agw import compat, config, dispatch, engine, library


ROOT = Path(__file__).parent
INVENTORY = json.loads((ROOT / "protocol_inventory.json").read_text())


class PiParityTests(unittest.IsolatedAsyncioTestCase):
    def test_pi_registered_request_surface_is_frozen_separately(self):
        methods = INVENTORY["pi_fork_registered_methods"]
        self.assertEqual(len(methods), 136)
        self.assertEqual(len(set(methods)), 136)
        payload = json.dumps(methods, separators=(",", ":")).encode()
        self.assertEqual(
            hashlib.sha256(payload).hexdigest(),
            "76f16196572ab7eefa051574b1356fd78ab873812fc0ffcb71e2125195f8ba87",
        )
        baseline = set(INVENTORY["upstream_0_177_4_methods"])
        self.assertEqual(
            INVENTORY["pi_fork_registered_baseline_methods"],
            sorted(set(methods) & baseline),
        )
        self.assertEqual(
            INVENTORY["pi_fork_registered_extra_methods"],
            sorted(set(methods) - baseline),
        )

    def test_shared_compat_router_respects_module_ownership(self):
        self.assertTrue(compat.PLACEHOLDERS <= compat.METHODS)
        self.assertTrue(compat.METHODS.isdisjoint(library.METHODS))
        self.assertFalse({"skills/list", "threadSection/list"} & compat.METHODS)
        self.assertFalse(
            {
                "thread/backgroundTerminals/list",
                "thread/backgroundTerminals/clean",
                "thread/backgroundTerminals/terminate",
            }
            & compat.METHODS
        )

    async def test_special_compatibility_routes_have_real_validated_responses(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "gateway"
            with (
                patch.object(config, "HOME", home),
                patch.object(engine, "HOME", home),
                patch.dict(os.environ, {"AGW_HOME": str(home)}),
            ):
                cfg = config.Config(config.init())
                host = engine.Host(cfg, cfg.profiles["echo-a"], "pi-parity", {}, engine.Echo)
                messages = []

                async def conn(message):
                    messages.append(message)

                try:
                    code = await host.handle(conn, {
                        "id": "mock", "method": "mock/experimentalMethod", "params": {"value": "echoed"},
                    })
                    self.assertEqual(code, 0)
                    self.assertEqual(messages[-1]["result"], {"echoed": "echoed"})
                    code = await host.handle(conn, {
                        "id": "flags", "method": "experimentalFeature/enablement/set",
                        "params": {"enablement": {"unknown": False}},
                    })
                    self.assertEqual(code, 0)
                    self.assertEqual(messages[-1]["result"], {"enablement": {}})
                    before = len(messages)
                    code = await host.handle(conn, {
                        "id": "enabled", "method": "experimentalFeature/enablement/set",
                        "params": {"enablement": {"mcp_connection_sharing": True,
                                                  "memories": False, "unknown": True}},
                    })
                    self.assertEqual(code, 0)
                    self.assertEqual(messages[-1]["result"], {"enablement": {}})
                    code = await host.handle(conn, {
                        "id": "bad-flag", "method": "experimentalFeature/enablement/set",
                        "params": {"enablement": {"unknown": 1}},
                    })
                    self.assertEqual(code, -32602)
                    self.assertEqual(len(messages), before + 2)
                    self.assertNotIn("result", messages[-1])
                    code = await host.handle(conn, {
                        "id": "diagnostics", "method": "server/diagnostics", "params": {},
                    })
                    self.assertEqual(code, 0)
                    process = messages[-1]["result"]["process"]
                    self.assertEqual(process["id"], os.getpid())
                    self.assertIsNone(process["residentMemoryBytes"])
                finally:
                    await host.close()


if __name__ == "__main__":
    unittest.main()
