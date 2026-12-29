import json
import unittest

from agw.model_lists import parse_models


class ModelListTests(unittest.TestCase):
    def test_pi_table_uses_provider_and_model_without_guessing_efforts(self):
        output = """\x1b[1mprovider  model                 context  max-out  thinking  images\x1b[0m
anthropic  claude-fable-5          1M       128K     yes       yes
openai     gpt-6-test              1M       128K     yes       no
anthropic  claude-fable-5          1M       128K     yes       yes
INFO       /Users/private          1M       128K     yes       yes
"""
        models = parse_models("pi", output)
        self.assertEqual(
            [m.id for m in models], ["anthropic/claude-fable-5", "openai/gpt-6-test"]
        )
        self.assertTrue(all(not m.efforts and m.default_effort is None for m in models))

    def test_verbose_and_plain_catalogs_keep_full_id_and_real_variants(self):
        meta = {
            "id": "aion-labs/aion-2.0",
            "providerID": "kilo",
            "name": "Aion 2.0",
            "api": {"url": "https://example.invalid/v1"},
            "capabilities": {"reasoning": True},
            "variants": {
                "high": {},
                "medium": {"thinking": {}},
                "unrecognized": {},
                "max": None,
            },
        }
        text = (
            "kilo/aion-labs/aion-2.0\n"
            + json.dumps(meta, indent=2)
            + """
kilo/other/model
kilo/aion-labs/aion-2.0
"""
        )
        for kind in ("opencode", "kilo"):
            with self.subTest(kind=kind):
                models = parse_models(kind, text)
                self.assertEqual(
                    [m.id for m in models],
                    ["kilo/aion-labs/aion-2.0", "kilo/other/model"],
                )
                selected = models[0]
                self.assertEqual(selected.native, selected.id)
                self.assertEqual(selected.name, "Aion 2.0")
                self.assertEqual(selected.efforts, ("medium", "high"))
                self.assertEqual(selected.default_effort, "medium")
                self.assertEqual(selected.route("high"), (selected.id, "high"))
                self.assertEqual(models[1].efforts, ())

    def test_variants_require_matching_metadata_and_valid_levels(self):
        text = (
            'provider/wrong\n{"id":"other","providerID":"provider","variants":{"high":{}}}\n'
            'provider/right\n{"id":"right","providerID":"provider","variants":{"custom":{},"high":false,"low":{}}}\n'
            'provider/broken\n{"id":\n'
        )
        models = parse_models("opencode", text)
        self.assertEqual([m.id for m in models], ["provider/right"])
        self.assertEqual(models[0].efforts, ("low",))
        self.assertEqual(models[0].default_effort, "low")

    def test_grok_authentication_and_default(self):
        listed = "Default model: grok-4.6\nAvailable models:\n- grok-4.5\n* grok-4.6 (default)\n"
        models = parse_models("grok", listed)
        self.assertEqual([m.id for m in models], ["grok-4.6", "grok-4.5"])
        self.assertTrue(all(not m.efforts for m in models))
        for prefix in (
            "You are not authenticated.\n",
            "Error: unauthorized\n",
            "Please sign in\n",
        ):
            self.assertEqual(parse_models("grok", prefix + listed), ())

    def test_diagnostics_and_malformed_input_do_not_become_models(self):
        bad = """https://example.invalid/v1
/Users/person/model
home/person/model
provider/../secret
provider/sk-synthetic-secret
provider/has space
{"model":"provider/fake"}
DEBUG provider/fake
"""
        for kind in ("pi", "opencode", "kilo", "grok", "unknown"):
            with self.subTest(kind=kind):
                self.assertEqual(parse_models(kind, bad), ())
                self.assertEqual(parse_models(kind, ""), ())
                self.assertEqual(parse_models(kind, None), ())
        self.assertEqual(parse_models("unknown", "provider/model"), ())
