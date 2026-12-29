"""Desktop thread/start metadata must never grant the host new capabilities."""

import tempfile
import unittest
from pathlib import Path

from agw import config, diagnostics, protocol


class DesktopStart(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        self.profile = config.Profile(
            "pi", "pi", "Pi", "/synthetic/pi", Path(scope.name).resolve(),
            ("windows/mistral-5-nano", "scoheart-ai-gateway/openai/gpt-6.3-astra"),
            {"model_capabilities": {
                "scoheart-ai-gateway/openai/gpt-6.3-astra": {
                    "efforts": ["medium", "high"], "default_effort": "medium"
                },
            }},
        )

    def test_desktop_tools_and_instructions_are_inert(self):
        marker = "untrusted-desktop-marker"
        row = {}
        ctx = diagnostics.CURRENT.set(row)
        self.addCleanup(diagnostics.CURRENT.reset, ctx)
        model = self.profile.models[1]
        params = {
            "model": model, "config": {"model_reasoning_effort": "high"},
            "approvalPolicy": "never", "sandbox": "danger-full-access",
            "ephemeral": None, "baseInstructions": marker, "developerInstructions": marker,
            "dynamicTools": [{"name": marker, "description": marker,
                              "inputSchema": {"type": "object"}}],
        }
        meta = protocol.new_thread(self.profile, params)
        reply = protocol.settings(meta)
        self.assertEqual(reply["model"], model)
        self.assertEqual(reply["reasoningEffort"], "high")
        self.assertEqual(reply["approvalPolicy"], "on-request")
        self.assertEqual(reply["sandbox"]["type"], "externalSandbox")
        self.assertFalse(meta["ephemeral"])
        self.assertNotIn(marker, repr((meta, reply, row)))
        self.assertIn("desktopToolsIgnored", row["picker"])
        self.assertIn("baseInstructionsIgnored", row["picker"])

    def test_desktop_tools_on_default_model(self):
        for tools in (None, [], [{"type": "namespace", "tools": []}]):
            meta = protocol.new_thread(self.profile, {"dynamicTools": tools, "ephemeral": False})
            self.assertEqual(meta["model"], self.profile.default)

    def test_unsupported_or_malformed_requests_remain_rejected(self):
        for bad in ({"ephemeral": True}, {"ephemeral": 0}, {"baseInstructions": ["x"]},
                    {"dynamicTools": {}}, {"dynamicTools": ["bad"]},
                    {"model": "unknown"}, {"projectId": "unknown"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                protocol.new_thread(self.profile, bad)
