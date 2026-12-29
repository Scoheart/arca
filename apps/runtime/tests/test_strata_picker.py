"""A picker level is meaningful only when its provider request changes too."""

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from agw import config, engine, protocol
from agw.cli_backends import Pi
from agw.freehand_worker import apply_strata_effort
from agw.strata_effort import PI_MODEL, CHAT_MODEL, PRESETS, request_options

if __package__:
    from .native_conversation import NativeClient
else:
    from native_conversation import NativeClient


def make_profile(kind, root):
    key = PI_MODEL if kind == "pi" else CHAT_MODEL
    options = {"model_capabilities": {key: {"strata_reasoning": True}}}
    if kind == "freehand":
        options.update(provider="openai-chat", api_base="http://127.0.0.1:18765/v1",
                       max_output_tokens=8192, context_window=262144)
    return config.Profile(kind, kind, kind, "/test", root, (key,), options)


class StrataPickerTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_settings_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.object(config, "HOME", home), patch.object(engine, "HOME", home):
                for kind in ("pi", "freehand"):
                    root = home / (kind + "-project")
                    root.mkdir()
                    p = make_profile(kind, root)
                    cfg = SimpleNamespace(limit=2, approval=5, idle=60)
                    host = engine.Host(cfg, p, "fixture", {})
                    try:
                        rpc = NativeClient(self, host).rpc
                        menu = (await rpc("model/list"))["data"][0]
                        self.assertEqual(menu["defaultReasoningEffort"], "low")
                        self.assertEqual([e["reasoningEffort"] for e in menu["supportedReasoningEfforts"]],
                                         ["low", "medium", "high", "xhigh", "max"])
                        start = await rpc("thread/start", cwd=str(root))
                        self.assertEqual(start["reasoningEffort"], "low")
                        key = start["thread"]["id"]
                        for level in PRESETS:
                            await rpc("config/batchWrite", edits=[
                                dict(keyPath="model", value=p.default, mergeStrategy="replace"),
                                dict(keyPath="model_reasoning_effort", value=level, mergeStrategy="replace"),
                            ])
                            self.assertEqual((await rpc("config/read"))["config"]["model_reasoning_effort"], level)
                            await rpc("thread/settings/update", threadId=key, effort=level)
                            self.assertEqual((await rpc("thread/resume", threadId=key))["reasoningEffort"], level)
                            self.assertEqual((await rpc("model/list"))["data"][0]["defaultReasoningEffort"], level)
                    finally:
                        await host.close()
                    host = engine.Host(cfg, p, "fixture", {})
                    try:
                        rpc = NativeClient(self, host).rpc
                        self.assertEqual((await rpc("thread/start", cwd=str(root)))["reasoningEffort"], "max")
                        self.assertEqual((await rpc("thread/resume", threadId=key))["reasoningEffort"], "max")
                    finally:
                        await host.close()

    def test_each_level_reaches_pi_and_freehand(self):
        agent = SimpleNamespace(provider=SimpleNamespace(name="openai-chat"), cfg=dict(
            provider="openai-chat", model=CHAT_MODEL, api_base="http://127.0.0.1:18765/v1",
            context_window=262144, auth="api_key", request_extra={"keep": 7},
        ))
        ctx = SimpleNamespace(options=make_profile("pi", Path("/tmp")).options,
                              state=Path("/tmp"), command="pi", model=PI_MODEL,
                              session_id=None, env={})
        for level, effort, budget in (("low", "low", 1024), ("medium", "high", 2048),
                                      ("high", "high", 3072), ("xhigh", "max", 4608),
                                      ("max", "max", 0), ("low", "low", 1024)):
            ctx.options["_effort"] = level
            args = Pi(ctx).arguments()
            self.assertEqual(args[args.index("--thinking") + 1], level)
            self.assertTrue(Path(args[args.index("--extension") + 1]).is_file())
            params = json.loads(ctx.env["AGW_STRATA_OPTIONS"])
            self.assertEqual(params, {"reasoning_effort": effort, "reasoning_budget_tokens": budget})
            apply_strata_effort(agent, params)
            self.assertEqual(agent.cfg["request_extra"], {**params, "keep": 7})
        agent.cfg["api_base"] = "https://example.invalid/v1"
        with self.assertRaises(ValueError):
            apply_strata_effort(agent, params)

    def test_profile_and_provider_isolation(self):
        pi = make_profile("pi", Path("/tmp"))
        with self.assertRaises(ValueError):
            protocol.new_thread(pi, {"effort": "imaginary"})
        other = SimpleNamespace(options=pi.options, model="scoheart-ai-gateway/openai/gpt-6.3-astra")
        self.assertIsNone(request_options(other))
        p = make_profile("freehand", Path("/tmp"))
        p.options["api_base"] = "https://example.invalid/v1"
        with self.assertRaises(ValueError):
            p.choice()
        pi = make_profile("pi", Path("/tmp"))
        pi.options["model_capabilities"][PI_MODEL]["thinking_budgets"] = {"low": 1}
        with self.assertRaises(ValueError):
            pi.choice()
