"""Explicit, side-effect-free compatibility responses for registered methods."""

from __future__ import annotations

from copy import deepcopy
import os

from . import protocol as rpc


_OWNED_ELSEWHERE = frozenset(
    {
        "skills/list",  # assets
        "threadSection/list",  # library
        "thread/backgroundTerminals/list",  # host operations
        "thread/backgroundTerminals/clean",
        "thread/backgroundTerminals/terminate",
    }
)
_EXTRA_READ_ONLY = frozenset(
    {
        "accountSession/list",
        "account/securitySetup/read",
        "account/voiceSettings/read",
        "thread/memory/read",
        "memory/status",
        "thread/realtime/list",
        "plugin/share/list",
        "plugin/skill/read",
        "plugin/reconcile",
        "externalAgentConfig/import/readHistories",
        "windowsSandbox/readiness",
        "windowsSandbox/setupStart",
        "account/login/cancel",
        "account/workspaceMessages/read",
        "account/bedrock/discover",
        "account/usage/read",
        "app/read",
        "thread/prediction/request",
        "userVerification/status",
    }
)
METHODS = frozenset(
    (set(rpc.NEUTRAL) - _OWNED_ELSEWHERE)
    | set(_EXTRA_READ_ONLY)
    | {
        "account/logout",
        "server/diagnostics",
        "mock/experimentalMethod",
        "experimentalFeature/enablement/set",
    }
)
PLACEHOLDERS = frozenset(
    (set(rpc.NEUTRAL) - _OWNED_ELSEWHERE) | set(_EXTRA_READ_ONLY)
) - {"thread/prediction/request"}

_RATE_LIMIT_EMPTY = {
    "limitId": None,
    "limitName": None,
    "normalModelSlug": None,
    "primary": None,
    "secondary": None,
    "credits": None,
    "individualLimit": None,
    "spendControlReached": None,
    "planType": None,
    "rateLimitReachedType": None,
}


def _neutral(method: str, params: dict) -> dict:
    if method == "account/rateLimits/read":
        return {
            "ordinaryUsageAllowed": None,
            "rateLimits": deepcopy(_RATE_LIMIT_EMPTY),
            "rateLimitsByLimitId": None,
            "rateLimitResetCredits": {"availableCount": 0, "credits": None},
            "accountId": None,
            "rateLimitUpsell": None,
        }
    if method == "account/usage/read":
        return {
            "dailyUsageBuckets": None,
            "summary": {
                "currentStreakDays": None,
                "lifetimeTokens": None,
                "longestRunningTurnSec": None,
                "longestStreakDays": None,
                "peakDailyTokens": None,
            },
            "threadUsage": None,
        }
    if method == "account/voiceSettings/read":
        return {"selected": "", "voices": []}
    if method == "thread/memory/read":
        return {"summary": None}
    if method == "memory/status":
        return {"v2ConsolidatedThreads": 0, "v2Ready": False}
    if method == "thread/realtime/list":
        return {
            "coverage": "unsupported",
            "data": [],
            "nextCursor": None,
            "projectedThroughItemIndex": 0,
            "snapshotEnd": 0,
        }
    if method == "app/read":
        app_ids = params.get("appIds")
        if not isinstance(app_ids, list) or any(not isinstance(item, str) for item in app_ids):
            raise ValueError("Invalid app ID list")
        return {"apps": [], "missingAppIds": list(dict.fromkeys(app_ids))}
    if method == "plugin/share/list":
        return {"data": []}
    if method == "plugin/skill/read":
        return {"contents": None}
    if method == "plugin/reconcile":
        return {
            "changedPlugins": [],
            "failedMaterializationRemotePluginIds": [],
            "failedRemotePluginIds": [],
        }
    if method == "externalAgentConfig/import/readHistories":
        return {"connectors": [], "data": []}
    if method == "windowsSandbox/readiness":
        return {"status": "notConfigured"}
    if method == "windowsSandbox/setupStart":
        return {"started": False}
    if method == "account/login/cancel":
        return {"status": "notFound"}
    if method == "account/workspaceMessages/read":
        return {"featureEnabled": False, "messages": []}
    if method == "account/bedrock/discover":
        return {"environmentCredentials": [], "profiles": []}
    return deepcopy(rpc.NEUTRAL.get(method, {}))


async def handle(host, conn, method, params, delivery) -> dict:
    if method == "account/logout":
        # This Gateway does not own external provider credentials or account
        # sessions, so logout must not imply that anything was revoked.
        raise NotImplementedError("Account logout is unavailable for external credentials")
    if method == "mock/experimentalMethod":
        value = params.get("value")
        if value is not None and not isinstance(value, str):
            raise ValueError("Invalid mock value")
        return {"echoed": value}
    if method == "experimentalFeature/enablement/set":
        enablement = params.get("enablement")
        if not isinstance(enablement, dict) or any(
            not isinstance(name, str) or type(enabled) is not bool
            for name, enabled in enablement.items()
        ):
            raise ValueError("Invalid feature enablement")
        # App Server filters unknown keys and returns only applied overrides.
        # This host advertises no experiments. Do not claim a flag was applied.
        return {"enablement": {}}
    if method == "server/diagnostics":
        return {
            "gauges": [
                {"name": "loaded_threads", "value": len(getattr(host, "engines", {}))}
            ],
            "process": {
                "id": os.getpid(),
                "physicalFootprintBytes": None,
                "residentMemoryBytes": None,
            },
        }
    if method == "thread/prediction/request":
        thread_id, source_turn_id = params.get("threadId"), params.get("sourceTurnId")
        if not isinstance(thread_id, str) or not thread_id or not isinstance(source_turn_id, str):
            raise ValueError("Invalid prediction request")
        delivery.notify(
            thread_id,
            "thread/prediction/updated",
            result={"text": None, "type": "completed"},
            sourceTurnId=source_turn_id,
            threadId=thread_id,
        )
        return {}
    if method == "userVerification/status":
        return {
            "credentialId": None,
            "unavailableMessage": "Pi has no Codex biometric verification provider",
            "unavailableReason": "providerUnavailable",
        }
    return _neutral(method, params)
