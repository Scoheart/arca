import json
from pathlib import Path
import unittest

from agw import catalog
from agw.registry import BACKENDS, REVISION, decode_backends


class RegistrySourceTests(unittest.TestCase):
    def test_shared_identity_never_registers_workers(self):
        self.assertEqual(set(BACKENDS), set(catalog.ADAPTERS) - {"echo"})
        self.assertRegex(REVISION, "^[0-9a-f]{40}$")
        self.assertEqual(catalog.ADAPTERS["claude"].agent_id, "claude-code")
        self.assertEqual(catalog.ADAPTERS["grok"].label, "Grok Build")
        self.assertEqual(catalog.ADAPTERS["grok"].agent_id, "grok-build")
        self.assertEqual(catalog.ADAPTERS["grok"].module, "messages")
        self.assertIsNone(catalog.ADAPTERS["echo"].agent_id)
        self.assertNotIn("echo", BACKENDS)
        with self.assertRaises(TypeError):
            BACKENDS["injected"] = BACKENDS["pi"]

    def test_invalid_projection_fails_closed(self):
        file = Path(catalog.__file__).with_name("registry.json")
        original = json.loads(file.read_bytes())
        for row in [{"label": "Demo", "agent": "unknown", "command": "sh"},
                    {"label": "Demo", "agent": "../bad"}, {"label": "", "agent": "bad"}]:
            with self.assertRaises(ValueError):
                decode_backends({"test": row})
        with self.assertRaises(ValueError):
            decode_backends({"pi": original["backends"]["pi"], "other": original["backends"]["pi"]})
