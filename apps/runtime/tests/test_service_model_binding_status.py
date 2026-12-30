import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw.config import Profile
from agw.service import Service

BASE = "https://ai-gateway.scoheart.com/api/model/v1"
MODEL = "openai/gpt-6-luna"
REVISION = "00000000-0000-4000-8000-000000000001"


class ServiceModelBindingStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agw-status-binding-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "workspace"
        models = self.root / "assets/models"
        models.mkdir(parents=True)
        for directory in (self.root, self.root / "assets", models):
            directory.chmod(0o700)
        registry = {
            "providers": {
                "new-provider": {
                    "name": "Synthetic Gateway",
                    "base_url": "https://ai-gateway.scoheart.com",
                    "protocols": {"openai-responses": {"endpoint_path": "/api/model/v1/responses"}},
                    "credential": {
                        "kind": "keychain", "store_id": "keychain", "locator": REVISION,
                        "revision": REVISION,
                        "service": "com.scoheart.agent-gateway.provider-credential." + REVISION,
                    },
                }
            },
            "profiles": {
                "new-luna": {
                    "provider_id": "new-provider", "protocol": "openai-responses", "model": MODEL,
                }
            },
        }
        self.write_private(models / "registry.json", registry)
        self.bindings_path = self.root / "remote-bindings.json"
        self.write_private(self.bindings_path, {"bindings": {}})
        self.environ = patch.dict("os.environ", {"GATEWAY_HOME": str(self.root)}, clear=False)
        self.environ.start()
        self.addCleanup(self.environ.stop)

        required = Profile(
            "freehand-local", "freehand", "Local Freehand", "/bin/true", Path(self.temp.name),
            (MODEL,), {"provider": "openai-responses", "api_base": BASE,
                      "arca_profile_id": "obsolete-value"},
        )
        unrelated = Profile(
            "freehand-other", "freehand", "Other Freehand", "/bin/true", Path(self.temp.name),
            ("other/model",), {"provider": "openai-chat", "api_base": "https://other.example/v1",
                                "api_key_env": "OTHER_API_KEY"},
        )
        invalid = Profile(
            "freehand-invalid", "freehand", "Invalid Freehand", "/bin/true", Path(self.temp.name),
            (MODEL,), {"provider": "openai-responses", "api_base": "https://ai-gateway.scoheart.com/model/v1",
                      "arca_profile_id": "obsolete-value"},
        )
        self.service = Service.__new__(Service)
        self.service.cfg = SimpleNamespace(profiles={p.key: p for p in (required, unrelated, invalid)},
                                           enabled={"freehand-local"}, limit=4, global_limit=30)
        self.service.hosts = {}
        self.service._draining = set()
        self.service.connections = {}
        self.service.errors = {}
        self.service.transport = SimpleNamespace(reader=None)
        self.service.journal = SimpleNamespace(degraded=False, pending=[], dropped=0)

    @staticmethod
    def write_private(path, value):
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def test_status_exposes_safe_binding_metadata_without_keychain_access(self):
        with patch("agw.gateway_model.subprocess.run") as security:
            status = self.service.status()
            agents = {agent["id"]: agent for agent in status["agents"]}
            freehand = agents["freehand-local"]
            self.assertTrue(freehand["modelBindingRequired"])
            self.assertTrue(freehand["bindingTargetValid"])
            self.assertFalse(freehand["bound"])
            self.assertEqual(freehand["requiredModel"], MODEL)
            self.assertEqual(freehand["requiredProtocol"], "openai-responses")

            unrelated = agents["freehand-other"]
            self.assertFalse(unrelated["modelBindingRequired"])
            self.assertNotIn("bound", unrelated)

            invalid = agents["freehand-invalid"]
            self.assertTrue(invalid["modelBindingRequired"])
            self.assertFalse(invalid["bindingTargetValid"])
            self.assertFalse(invalid["bound"])
            self.assertEqual(invalid["requiredModel"], MODEL)
            self.assertEqual(invalid["requiredProtocol"], "openai-responses")

            self.write_private(self.bindings_path, {"bindings": {"freehand-local": "new-luna"}})
            rebound = {agent["id"]: agent for agent in self.service.status()["agents"]}["freehand-local"]
            self.assertTrue(rebound["bound"])
            self.assertEqual(rebound["profileId"], "new-luna")

            payload = json.dumps(status) + json.dumps(rebound)
            self.assertNotIn("credential", payload)
            self.assertNotIn("com.scoheart.agent-gateway.provider-credential.", payload)
            self.assertNotIn("synthetic-secret", payload)
            security.assert_not_called()
