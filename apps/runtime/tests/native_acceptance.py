"""Run a fixed, offline native adapter acceptance matrix, one case at a time."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agw.catalog import ADAPTERS


# Each entry points to an existing deterministic protocol/loopback test. Qoder
# and CodeBuddy are limited to no-prompt SDK initialization tests.
CASES = (
    (
        "OpenCode",
        "CLI + loopback model, first turn/resume",
        "tests.test_worker_local.LocalWorkerTests.test_opencode_mobile_first_send_and_resume",
    ),
    (
        "Freehand",
        "local worker, approval and resume",
        "tests.test_worker_local.LocalWorkerTests.test_freehand_approval_and_resume",
    ),
    (
        "Kimi",
        "CLI + loopback model, first turn/resume",
        "tests.test_kimi_mobile_local.KimiMobileLocal.test_real_first_send_and_resume",
    ),
    (
        "Claude",
        "CLI + loopback Anthropic, approval/resume",
        "tests.test_claude_local.ClaudeLocalTest.test_stream_approval_and_resume",
    ),
    (
        "Qoder",
        "SDK initialization only",
        "tests.test_sdk_offline.OfflineSDKTests.test_qoder_initialization",
    ),
    (
        "CodeBuddy",
        "SDK initialization only",
        "tests.test_sdk_offline.OfflineSDKTests.test_codebuddy_initialization",
    ),
    (
        "Pi",
        "CLI + loopback model, first turn/resume",
        "tests.test_native_mobile_local.NativeMobileLocal.test_pi_mobile_first_send_and_resume",
    ),
    (
        "Gemini",
        "CLI + loopback model, first turn/resume",
        "tests.test_native_mobile_local.NativeMobileLocal.test_gemini_mobile_first_send_and_resume",
    ),
    (
        "Antigravity",
        "CLI + loopback Gemini, conversation",
        "tests.test_antigravity_local.AntigravityLocal.test_local_gemini_conversation",
    ),
    (
        "Droid",
        "CLI + loopback model, approval/resume",
        "tests.test_droid.DroidLocalTests.test_native_custom_model_mobile_and_resume",
    ),
    (
        "Copilot",
        "CLI + loopback model, first turn/resume",
        "tests.test_vendor_sdks.CopilotLocalTests.test_native_byok_mobile_first_send_and_resume",
    ),
    (
        "Qwen",
        "CLI + loopback model, first turn/resume",
        "tests.test_worker_local.LocalWorkerTests.test_qwen_mobile_first_send_and_resume",
    ),
    (
        "Kilo",
        "CLI + loopback model, first turn/resume",
        "tests.test_worker_local.LocalWorkerTests.test_kilo_mobile_first_send_and_resume",
    ),
    (
        "Grok",
        "CLI + loopback model, first turn/resume",
        "tests.test_message_adapters.MessageAdapterTests.test_grok_real_loopback_mobile_resume",
    ),
    (
        "Cursor",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_vendor.NativeVendorTests.test_host_cursor_first_turn_and_cold_resume",
    ),
    (
        "Amp",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_vendor.NativeVendorTests.test_host_amp_first_turn_and_cold_resume",
    ),
    (
        "Auggie",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_vendor.NativeVendorTests.test_host_auggie_first_turn_and_cold_resume",
    ),
    (
        "Codex",
        "Installed Codex + loopback Responses, first turn/cold resume",
        "tests.test_native_rpc_local.CodexLocalResponses.test_first_turn_and_cold_restart_resume_use_local_responses",
    ),
    (
        "DeepSeek",
        "Installed DSH + loopback Messages, first turn/cold resume",
        "tests.test_native_rpc_local.DeepSeekLocalMessages.test_real_sdk_first_turn_and_cold_resume_use_local_messages",
    ),
    (
        "Cline",
        "Installed Cline + loopback, Gateway public-history replay",
        "tests.test_native_rpc_local.ClineLocalOpenAI.test_real_cli_plan_turns_replay_public_history_after_process_restart",
    ),
    (
        "ZCode",
        "Installed ZCode + loopback model, first turn/cold resume",
        "tests.test_native_stream.NativeStreamTests.test_zcode_profile_sandbox_loopback_resume",
    ),
    (
        "MiniMax",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_gateway_integration.NativeGatewayIntegration.test_host_minimax_first_turn_and_cold_resume",
    ),
    (
        "Junie",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_gateway_integration.NativeGatewayIntegration.test_host_junie_first_turn_and_cold_resume",
    ),
    (
        "Goose",
        "Installed Goose + loopback OpenAI, first turn/cold resume",
        "tests.test_native_stream.NativeStreamTests.test_goose_profile_openai_loopback_resume_keeps_context",
    ),
    (
        "Vibe",
        "Installed Vibe + loopback OpenAI, first turn/cold resume",
        "tests.test_native_stream.NativeStreamTests.test_vibe_profile_local_provider_loopback_resume",
    ),
    (
        "Kiro",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_gateway_integration.NativeGatewayIntegration.test_host_kiro_first_turn_and_cold_resume",
    ),
    (
        "Devin",
        "Host + native CLI fixture, first turn/cold resume",
        "tests.test_native_gateway_integration.NativeGatewayIntegration.test_host_devin_first_turn_and_cold_resume",
    ),
)


def main():
    ok = True
    kind_aliases = {"DeepSeek": "dsh", "MiniMax": "minimax", "ZCode": "zcode"}
    mapped_kinds = {kind_aliases.get(name, name.lower()) for name, _, _ in CASES}
    actual_kinds = set(ADAPTERS) - {"echo"}
    if actual_kinds != mapped_kinds or len(CASES) != len(mapped_kinds):
        print(
            "catalog mapping mismatch: "
            f"missing={sorted(actual_kinds - mapped_kinds)}, "
            f"extra={sorted(mapped_kinds - actual_kinds)}, "
            f"duplicateRows={len(CASES) - len(mapped_kinds)}"
        )
        return 1
    for name, level, test_name in CASES:
        suite = unittest.defaultTestLoader.loadTestsFromName(test_name)
        result = unittest.TestResult()
        suite.run(result)
        if result.skipped:
            status = "SKIP"
            ok = False
        elif result.failures or result.errors or result.testsRun != 1:
            status = "FAIL"
            ok = False
        else:
            status = "PASS"
        print(f"{name} | {level} | {status}")
        for test, detail in (*result.failures, *result.errors, *result.skipped):
            print(f"  {test}: {detail.splitlines()[-1] if detail else 'skipped'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
