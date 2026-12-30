import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agw.backend import Context
from agw.native import freehand_options

MODEL = "openai/gpt-6-luna"
BASE = "https://ai-gateway.scoheart.com/api/model/v1"


class FreehandGatewayOptionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        workspace = self.home / ".agent-gateway/workspace"
        models = workspace / "assets/models"
        models.mkdir(parents=True)
        for directory in (workspace.parent, workspace, workspace / "assets", models):
            directory.chmod(0o700)
        registry = {
            "profiles": {"fresh": {"provider_id": "gw", "model": MODEL, "protocol": "openai-responses"}},
            "providers": {"gw": {"base_url": "https://ai-gateway.scoheart.com/api/model/v1",
                "protocols": {"openai-responses": {"endpoint_path": "/responses"}},
                "credential": {"kind": "keychain", "store_id": "keychain",
                    "locator": "00000000-0000-4000-8000-000000000001",
                    "revision": "00000000-0000-4000-8000-000000000001",
                    "service": "com.scoheart.agent-gateway.provider-credential.00000000-0000-4000-8000-000000000001"}}},
        }
        (models / "registry.json").write_text(json.dumps(registry))
        (models / "registry.json").chmod(0o600)
        self.bindings = workspace / "remote-bindings.json"
        self.bindings.write_text(json.dumps({"bindings": {"freehand-local": "fresh"}}))
        self.bindings.chmod(0o600)
        home_patch = patch("agw.gateway_model.Path.home", return_value=self.home)
        home_patch.start()
        self.addCleanup(home_patch.stop)

    def context(self, **options):
        value = {"provider": "openai-responses", "api_base": BASE, "arca_profile_id": "stale-and-ignored"}
        value.update(options)
        return Context("freehand", self.home, self.home, "/unused", {}, model=MODEL,
                       options={**value, "_agw_host_id": "freehand-local"})

    def test_old_option_does_not_source_or_select_credential(self):
        options = freehand_options(self.context())
        self.assertEqual(options["provider"], "openai-responses")
        self.assertEqual(options["model"], MODEL)
        self.assertEqual(options["api_base"], BASE)
        self.assertEqual(options["auth"], "none")
        self.assertNotIn("arca_profile_id", options)
        self.assertNotIn("api_key_env", options)

    def test_missing_binding_fails_closed_without_environment_fallback(self):
        self.bindings.unlink()
        context = self.context()
        with self.assertRaisesRegex(ValueError, "Configure Model"):
            freehand_options(context)

    def test_wrong_model_protocol_and_other_host_are_rejected(self):
        mismatched_model = self.context()
        mismatched_model.model = "openai/gpt-6.3-astra"
        for context in (mismatched_model, self.context(provider="openai-chat")):
            with self.assertRaises(ValueError):
                freehand_options(context)
        other = self.context()
        other.options["_agw_host_id"] = "unrelated-freehand"
        with self.assertRaisesRegex(ValueError, "Configure Model"):
            freehand_options(other)

    def test_old_marker_never_repairs_a_wrong_endpoint_or_conflicting_key_source(self):
        for context in (
            self.context(api_base="https://ai-gateway.scoheart.com/model/v1"),
            self.context(api_key_env="OPENAI_API_KEY"),
        ):
            with self.assertRaises(ValueError):
                freehand_options(context)

    def test_no_valid_target_does_not_start_gateway_binding(self):
        context = Context("freehand", self.home, self.home, "/unused", {}, model=MODEL,
                          options={"provider": "openai-chat", "api_base": "https://elsewhere.example/v1",
                                   "api_key_env": "OPENAI_API_KEY", "_agw_host_id": "freehand-local"})
        context.env["OPENAI_API_KEY"] = "synthetic-test-value"
        options = freehand_options(context)
        self.assertEqual(options["auth"], "api_key")
        self.assertEqual(options["api_base"], "https://elsewhere.example/v1")

    def test_external_key_auth_is_preserved_even_on_gateway_host(self):
        context = Context("freehand", self.home, self.home, "/unused", {}, model=MODEL,
                          options={"provider": "openai-chat", "api_base": BASE,
                                   "api_key_env": "OPENAI_API_KEY", "_agw_host_id": "freehand-local"})
        context.env["OPENAI_API_KEY"] = "synthetic-test-value"
        options = freehand_options(context)
        self.assertEqual(options["auth"], "api_key")
        self.assertEqual(options["api_key_env"], "OPENAI_API_KEY")
