import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agw.backend import LoginRequired
from agw.gateway_model import read_gateway_key

REV = "00000000-0000-4000-8000-000000000001"
SECRET = "synthetic-test-key"
BASE = "https://ai-gateway.scoheart.com/api/model/v1"


class GatewayModelBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home / ".agent-gateway/workspace"
        self.registry_path = self.root / "assets/models/registry.json"
        self.registry_path.parent.mkdir(parents=True)
        for directory in (self.root.parent, self.root, self.root / "assets", self.root / "assets/models"):
            directory.chmod(0o700)
        self.registry = {
            "profiles": {"fresh-profile": {"provider_id": "fresh-provider", "model": "openai/gpt-6-luna", "protocol": "openai-completions"}},
            "providers": {"fresh-provider": {
                "base_url": "https://ai-gateway.scoheart.com",
                "protocols": {"openai-completions": {"endpoint_path": "/api/model/v1/chat/completions"}},
                "credential": {"kind": "keychain", "store_id": "keychain", "locator": REV, "revision": REV,
                               "service": "com.scoheart.agent-gateway.provider-credential." + REV},
            }},
        }
        self.save(self.registry_path, self.registry)
        self.bindings_path = self.root / "remote-bindings.json"
        self.save(self.bindings_path, {"bindings": {"freehand-local": "fresh-profile"}})
        self.home_patch = patch("agw.gateway_model.Path.home", return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.security = patch("agw.gateway_model.subprocess.run", return_value=subprocess.CompletedProcess([], 0, self.envelope().encode()))
        self.run = self.security.start()
        self.addCleanup(self.security.stop)

    def envelope(self, **changes):
        value = {"providerID": "fresh-provider", "protocolName": "openai-completions", "destination": BASE + "/chat/completions", "secret": SECRET}
        value.update(changes)
        return json.dumps(value)

    @staticmethod
    def save(path, value):
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def test_fresh_mapping_reads_new_profile_secret(self):
        self.assertEqual(read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", BASE), SECRET)
        args = self.run.call_args.args[0]
        self.assertEqual(args[3], "com.scoheart.agent-gateway.provider-credential." + REV)
        self.assertNotIn(SECRET, repr(args))

    def test_old_arca_profile_never_falls_back(self):
        self.bindings_path.unlink()
        with patch("agw.gateway_model.subprocess.run") as security:
            with self.assertRaises(LoginRequired):
                read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", BASE)
            security.assert_not_called()

    def test_other_host_is_not_affected_by_explicit_mapping(self):
        with self.assertRaises(LoginRequired):
            read_gateway_key("other-freehand", "openai-completions", "openai/gpt-6-luna", BASE)
        self.run.assert_not_called()

    def test_protocol_destination_model_and_envelope_are_exact(self):
        for protocol, model, api_base, route, envelope in (
            ("openai-responses", "openai/gpt-6-luna", BASE, "/api/model/v1/responses", self.envelope(protocolName="openai-responses", destination=BASE + "/responses")),
            ("openai-completions", "openai/gpt-6-luna", BASE, "/model/v1/chat/completions", self.envelope()),
            ("openai-completions", "openai/gpt-6-astra", BASE, "/api/model/v1/chat/completions", self.envelope()),
            ("openai-completions", "openai/gpt-6-luna", "https://other.example/v1", "/api/model/v1/chat/completions", self.envelope()),
        ):
            with self.subTest(protocol=protocol, model=model, api_base=api_base, route=route):
                self.registry["profiles"]["fresh-profile"].update(model=model, protocol=protocol)
                self.registry["providers"]["fresh-provider"]["protocols"] = {protocol: {"endpoint_path": route}}
                self.save(self.registry_path, self.registry)
                with patch("agw.gateway_model.subprocess.run", return_value=subprocess.CompletedProcess([], 0, envelope.encode())) as security:
                    with self.assertRaises(LoginRequired):
                        read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", api_base)
                    security.assert_not_called()

    def test_envelope_purpose_mismatch_fails_closed(self):
        with patch("agw.gateway_model.subprocess.run", return_value=subprocess.CompletedProcess([], 0, self.envelope(providerID="other").encode())):
            with self.assertRaises(LoginRequired):
                read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", BASE)

    def test_duplicate_json_keys_fail_closed(self):
        self.registry_path.write_text('{"profiles":{},"profiles":{"fresh-profile":{}}}')
        self.registry_path.chmod(0o600)
        with patch("agw.gateway_model.subprocess.run") as security:
            with self.assertRaises(LoginRequired):
                read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", BASE)

    def test_responses_and_completions_must_each_match_their_final_destination(self):
        expected = {
            "protocolName": "openai-responses",
            "destination": BASE + "/responses",
            "secret": SECRET,
        }
        self.registry["profiles"]["fresh-profile"]["protocol"] = "openai-responses"
        self.registry["providers"]["fresh-provider"]["base_url"] = BASE
        self.registry["providers"]["fresh-provider"]["protocols"] = {
            "openai-responses": {"endpoint_path": "/responses"}
        }
        self.save(self.registry_path, self.registry)
        payload = {"providerID": "fresh-provider", **expected}
        with patch("agw.gateway_model.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload).encode())):
            self.assertEqual(read_gateway_key("freehand-local", "openai-responses", "openai/gpt-6-luna", BASE), SECRET)
        self.registry["providers"]["fresh-provider"]["protocols"]["openai-responses"]["endpoint_path"] = "/model/v1/responses"
        self.save(self.registry_path, self.registry)
        with patch("agw.gateway_model.subprocess.run") as security:
            with self.assertRaises(LoginRequired):
                read_gateway_key("freehand-local", "openai-responses", "openai/gpt-6-luna", BASE)
            security.assert_not_called()
            security.assert_not_called()
        self.save(self.registry_path, self.registry)
        with patch("agw.gateway_model.subprocess.run", return_value=subprocess.CompletedProcess([], 0,
                b'{"providerID":"fresh-provider","providerID":"other","protocolName":"openai-completions","destination":"https://ai-gateway.scoheart.com/api/model/v1/chat/completions","secret":"synthetic-test-key"}')):
            with self.assertRaises(LoginRequired):
                read_gateway_key("freehand-local", "openai-completions", "openai/gpt-6-luna", BASE)
