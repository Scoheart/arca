"""Fixed offline checks for gateway OpenAI model contracts and doctor output."""

import json
import tempfile
import unittest
from pathlib import Path

from agw.gateway_contracts import (
    PI_APIS,
    expected_pi_model,
    validate_pi_models,
    validate_grok_config,
)
from agw.doctor import inspect_profiles
from agw import catalog


class GatewayContractTests(unittest.TestCase):
    def test_known_route_projection_is_mergeable_pi_model_json(self):
        luna = expected_pi_model("openai/gpt-6-luna")
        astra = expected_pi_model("openai/gpt-6.3-astra")
        self.assertEqual(luna["api"], "openai-responses")
        self.assertEqual(luna["id"], "openai/gpt-6-luna")
        self.assertEqual(luna["thinkingLevelMap"], {
            "off": "none", "minimal": None, "low": "low", "medium": "medium",
            "high": "high", "xhigh": "xhigh", "max": "max",
        })
        self.assertIsNone(astra["thinkingLevelMap"]["off"])
        self.assertEqual(set(luna), {"id", "api", "reasoning", "thinkingLevelMap"})
        self.assertNotIn("reasoning_effort", luna)

    def test_pi_model_validation_rejects_wrong_protocol_and_effort_without_echo(self):
        data = {"providers": {"scoheart-ai-gateway": {
            "baseUrl": "https://ai-gateway.scoheart.com/api/model/v1",
            "api": "openai-responses",
            "apiKey": "secret-placeholder",
            "models": [{
                "id": "openai/gpt-6-luna",
                "name": "Luna",
                "reasoning": True,
                "thinkingLevelMap": {
                    "off": "none", "minimal": None, "low": "low", "medium": "medium",
                    "high": "high", "xhigh": "xhigh", "max": "max",
                },
            }],
        }}}
        result = validate_pi_models(data)
        self.assertEqual(result[0]["status"], "ok")
        self.assertEqual(result[0]["differences"], [])
        self.assertNotIn("reasoning_effort", json.dumps(result))
        data["providers"]["scoheart-ai-gateway"]["api"] = "openai-completions"
        result = validate_pi_models(data)
        self.assertEqual(result[0]["status"], "mismatch")
        self.assertEqual(result[0]["differences"], ["api"])
        self.assertIn("openai-responses", PI_APIS)
        self.assertNotIn("secret-placeholder", json.dumps(result))

    def test_unknown_endpoint_and_same_name_third_party_are_never_verified(self):
        data = {"providers": {"scoheart-ai-gateway": {
            "baseUrl": "https://private.invalid/v1", "api": "openai-responses",
            "apiKey": "synthetic", "models": [{"id": "openai/gpt-6-luna", "reasoning": True}],
        }, "gateway": {
            "baseUrl": "https://ai-gateway.scoheart.com/api/model/v1", "api": "openai-responses",
            "models": [{"id": "openai/gpt-6-luna", "reasoning": True}],
        }}}
        result = validate_pi_models(data)
        self.assertEqual([x["status"] for x in result], ["unverified"])
        serialized = json.dumps(result)
        self.assertNotIn("private.invalid", serialized)
        self.assertNotIn("synthetic", serialized)

    def test_sampling_inheritance_is_kept_and_forced_effort_is_flagged(self):
        model = {
            "id": "openai/gpt-6-luna", "reasoning": True,
            "thinkingLevelMap": expected_pi_model("openai/gpt-6-luna")["thinkingLevelMap"],
            "samplingParams": {"temperature": 0.2},
            "samplingParamsByThinkingLevel": {
                "max": {"reasoning": {"effort": "max"}},
            },
        }
        data = {"providers": {"scoheart-ai-gateway": {
            "baseUrl": "https://ai-gateway.scoheart.com/api/model/v1",
            "api": "openai-responses", "models": [model],
        }}}
        self.assertEqual(validate_pi_models(data)[0]["status"], "ok")
        model["samplingParams"] = {"reasoning": {"effort": "none"}}
        result = validate_pi_models(data)[0]
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["remove"], ["samplingParams.reasoning.effort"])

    def test_grok_audit_recognizes_only_synthetic_known_profile_and_api(self):
        config = {"model": {"scoheart-gateway-luna": {
            "model": "openai/gpt-6-luna",
            "base_url": "http://127.0.0.1:18852/v1",
            "api_backend": "chat_completions",
        }}}
        result = validate_grok_config(config)
        self.assertEqual(result[0]["status"], "mismatch")
        self.assertEqual(result[0]["differences"], ["api_backend"])
        config["model"]["scoheart-gateway-luna"]["api_backend"] = "responses"
        self.assertEqual(validate_grok_config(config)[0]["status"], "ok")
        config["model"]["scoheart-gateway-luna"]["base_url"] = "https://third-party.invalid"
        result = validate_grok_config(config)
        self.assertEqual(result[0]["status"], "unverified")
        self.assertNotIn("third-party.invalid", json.dumps(result))

    def test_doctor_lists_every_native_kind_and_sanitizes_profile_details(self):
        class Profile:
            def __init__(self, kind, command, options, models=()):
                self.kind, self.command, self.options, self.models = kind, command, options, models

        profiles = {
            "private-device-name": Profile("freehand", "/private/path/agy", {
                "provider": "openai-responses", "model": "openai/gpt-6-luna",
                "api_base": "https://secret.invalid/hidden",
            }, ("openai/gpt-6-luna",)),
            "freehand-chat": Profile("freehand", "/bin/freehand", {
                "provider": "openai-chat", "api_base": "https://ai-gateway.scoheart.com/api/model/v1",
            }, ("openai/gpt-6-luna",)),
            "pi-one": Profile("pi", "/bin/pi", {}),
        }
        rows = inspect_profiles(profiles, {"private-device-name"})
        self.assertEqual({r["kind"] for r in rows}, set(catalog.ADAPTERS) - {"echo"})
        freehand = next(r for r in rows if r["kind"] == "freehand")
        self.assertEqual(freehand["state"], "enabled")
        self.assertEqual(freehand["binding"], "explicit")
        self.assertNotIn("private-device-name", json.dumps(rows))
        self.assertNotIn("secret.invalid", json.dumps(rows))
        self.assertEqual(freehand["issue"], "gateway-api-mismatch")

    def test_pi_models_argument_is_read_only_and_reports_only_safe_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            original = json.dumps({"providers": {"scoheart-ai-gateway": {
                "api": "openai-responses", "baseUrl": "https://ai-gateway.scoheart.com/api/model/v1",
                "apiKey": "synthetic", "models": [{"id": "openai/gpt-6-luna", "reasoning": True,
                    "thinkingLevelMap": {"off": "none", "max": "max"},
                    "samplingParams": {"reasoning_effort": "none"}}]
            }}})
            path.write_text(original)
            data = json.loads(path.read_text())
            result = validate_pi_models(data)
            self.assertEqual(path.read_text(), original)
            self.assertEqual(result[0]["status"], "mismatch")
            self.assertIn("thinkingLevelMap", result[0]["differences"])
            self.assertIn("samplingParams.reasoning_effort", result[0]["remove"])
            self.assertNotIn("synthetic", json.dumps(result))
