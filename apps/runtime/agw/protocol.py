"""Projection for the Codex app-server v2 client. Host actions are intentionally narrow."""

from __future__ import annotations

import sys
import time
import uuid

from . import mobile_approval
from .catalog import ADAPTERS
from .diagnostics import flag
from .strata_effort import description as effort_description
from .config import BASE, allowed
from .models import requested, object_field
from .store import page, uid

COMPAT_VERSION = (BASE / "transport/COMPAT_VERSION").read_text().strip()
POLICY = {"type": "externalSandbox", "networkAccess": "enabled"}
EMPTY_PAGE = {"data": [], "nextCursor": None}
NEUTRAL = {
    "configRequirements/read": {
        "requirements": None,
        "supportsIndependentSpeedModes": False,
    },
    "accountSession/list": {"activeSessionId": None, "sessions": []},
    "account/securitySetup/read": {"notice": None},
    "account/read": {
        "account": None,
        "requiresOpenaiAuth": False,
        "userId": None,
        "workspaceRouting": None,
    },
    "getAuthStatus": {
        "authMethod": None,
        "authToken": None,
        "requiresOpenaiAuth": False,
    },
    "account/rateLimits/read": {
        "rateLimits": {
            "primary": None,
            "secondary": None,
            "credits": None,
            "planType": None,
        },
        "rateLimitsByLimitId": None,
    },
    "plugin/list": {
        "featuredPluginIds": [],
        "marketplaceLoadErrors": [],
        "marketplaces": [],
    },
    "plugin/installed": {"marketplaceLoadErrors": [], "marketplaces": []},
    "app/installed": {"apps": []},
    "externalAgentConfig/detect": {"items": [], "connectors": []},
    "account/featureRequirements/read": {"requirements": None},
    **{
        k: EMPTY_PAGE
        for k in (
            "threadSection/list",
            "app/list",
            "experimentalFeature/list",
            "permissionProfile/list",
            "mcpServerStatus/list",
            "plugin/search",
            "thread/backgroundTerminals/list",
        )
    },
    **{k: {"data": []} for k in ("skills/list", "hooks/list")},
}


def project_id(profile):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, profile.key + ":" + str(profile.root)))


def project(profile):
    epoch = int(profile.root.stat().st_ctime)
    return dict(
        id=project_id(profile),
        name=profile.root.name,
        roots=[{"path": str(profile.root)}],
        metadata={},
        createdAt=epoch,
        updatedAt=epoch,
    )


def host_model(profile, key, default_effort=None):
    item = profile.choice(key)
    is_default = item.id == profile.default
    level = item.effort(default_effort if is_default else None)
    return dict(
        id=item.id,
        model=item.id,
        displayName=item.name,
        description="AI Gateway · Freehand"
        if profile.luna_responses
        else ADAPTERS[profile.kind].label,
        hidden=False,
        isDefault=is_default,
        supportedReasoningEfforts=[
            {"reasoningEffort": value, "description": effort_description(profile, key, value)}
            for value in item.efforts
        ],
        defaultReasoningEffort=level or "none",
        inputModalities=["text"],
        supportsPersonality=False,
        additionalSpeedTiers=[],
        serviceTiers=[],
        upgrade=None,
        upgradeInfo=None,
        availabilityNux=None,
    )


def published_models(profile, default_effort):
    """The local inspector and remote client must see the same ordered list."""
    first = profile.default
    keys = (first, *(k for k in profile.catalog if k != first))
    return [host_model(profile, k, default_effort) for k in keys]


def new_thread(profile, params, default_effort=None, *, cwd=None):
    if params.get("projectId") not in (None, project_id(profile)):
        raise ValueError("Unknown project")
    # A durable desktop chat may advertise client tools and prompt overrides.
    # This gateway uses the backend's tools and instructions exclusively.
    # Never forward these fields, persist them, or log their contents.
    ephemeral = params.get("ephemeral")
    tools = params.get("dynamicTools")
    instructions = params.get("baseInstructions")
    if ephemeral is True:
        # Silently storing a requested temporary conversation is not safe.
        raise ValueError("Temporary threads are not supported by this host")
    if ephemeral is not None and ephemeral is not False:
        raise ValueError("Unsupported thread configuration")
    if tools is not None and (
        not isinstance(tools, list) or not all(isinstance(tool, dict) for tool in tools)
    ):
        raise ValueError("Unsupported thread configuration")
    if instructions is not None and not isinstance(instructions, str):
        raise ValueError("Unsupported thread configuration")
    if tools:
        flag("desktopToolsIgnored")
    if instructions:
        flag("baseInstructionsIgnored")
    key = uid()
    model, effort = requested(profile, params, effort=default_effort)
    now = int(time.time())
    return dict(
        id=key,
        sessionId=key,
        projectId=project_id(profile),
        preview="",
        name=None,
        ephemeral=False,
        modelProvider=profile.model_provider,
        model=model,
        createdAt=now,
        updatedAt=now,
        source="appServer",
        cliVersion=COMPAT_VERSION,
        gitInfo=None,
        path=None,
        agentNickname=None,
        agentRole=None,
        historyMode=params.get("historyMode") or "legacy",
        cwd=cwd if cwd is not None else str(allowed(profile.root, params.get("cwd"))),
        _effort=effort,
    )


def settings(meta, profile=None):
    result = dict(
        model=meta["model"],
        modelProvider=meta["modelProvider"],
        cwd=meta["cwd"],
        approvalPolicy="on-request",
        approvalsReviewer="user",
        sandbox=POLICY,
        activePermissionProfile=None,
        collaborationMode=None,
        disabledPluginIds=[],
        runtimeWorkspaceRoots=[meta["cwd"]],
        reasoningEffort=meta.get("_effort"),
        serviceTier=None,
        instructionSources=[],
        multiAgentMode="explicitRequestOnly",
    )
    if profile is not None and (mode := mobile_approval.selected(profile, meta)):
        result.update(mobile_approval.thread_view(mode, meta["cwd"]))
    return result


def validate_settings_change(params):
    """An explicit settings edit may not weaken the host's policy."""
    sandbox = object_field(params.get("sandboxPolicy"))
    if (
        params.get("approvalPolicy") in ("never", "on-failure")
        or sandbox.get("type") == "dangerFullAccess"
    ):
        raise ValueError("Cannot relax execution policy")


def can_resume_model(profile, before, after):
    if not profile.choice(after).native:
        return False
    if ADAPTERS[profile.kind].resume_with_model:
        return True
    # Only explicitly configured local Chat models share this connection,
    # transcript format and per-turn budget contract.
    return (
        profile.kind == "freehand"
        and profile.options.get("local_model_switch") is True
        and all(
            "thinking_budgets"
            in profile.options.get("model_capabilities", {}).get(k, {})
            for k in (before, after)
        )
    )


def apply_model_settings(profile, meta, params, *, native, running=False):
    """Project the picker fields only. Client execution options never reach a worker."""
    model, effort = requested(
        profile, params, current=meta["model"], effort=meta.get("_effort")
    )
    if model != meta["model"] and (
        running or native and not can_resume_model(profile, meta["model"], model)
    ):
        raise ValueError("Start another thread to change model")
    meta.update(model=model, _effort=effort)


def thread_settings(meta, profile=None):
    # ThreadSettings uses "effort", unlike thread/start and resume.
    cfg = settings(meta, profile)
    cfg["sandboxPolicy"] = cfg.pop("sandbox")
    cfg["effort"] = cfg.pop("reasoningEffort")
    cfg["collaborationMode"] = {
        "mode": "default",
        "settings": {
            "model": cfg["model"],
            "reasoning_effort": cfg["effort"],
            "developer_instructions": None,
        },
    }
    cfg.update(summary=None, personality=None)
    return cfg


def turn_settings(profile, run, params):
    if not run or run.turn["id"] != params.get("turnId"):
        return {"status": "targetUnavailable"}
    # Native workers freeze settings on submission. Confirm the current
    # settings, but never claim that a live worker changed its configuration.
    fields = {"threadId", "turnId", "model", "effort", "approvalsReviewer"}
    if (
        any(v is not None and k not in fields for k, v in params.items())
        or params.get("approvalsReviewer") not in (None, "user")
        or params.get("effort") not in (None, run.meta.get("_effort") or "none")
        or profile.model(params.get("model") or run.meta["model"]) != run.meta["model"]
    ):
        raise ValueError("Use thread/settings/update for subsequent turns")
    return {"status": "applied"}


def text_input(params):
    values = params.get("input")
    if not isinstance(values, list) or not values:
        raise ValueError("Text input required")
    projected = []
    images = 0
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("Invalid turn input")
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            projected.append(item["text"])
        elif kind in ("image", "localImage"):
            images += 1
            if images > 8:
                raise ValueError("Too many images")
            if kind == "localImage" and (not isinstance(item.get("path"), str) or len(item["path"]) > 4096):
                raise ValueError("Invalid image reference")
            projected.append("[Attached image]")
        else:
            raise ValueError("Only text and image input are supported")
    text = "\n".join(projected)
    if not text.strip() or len(text.encode()) > 131072 or "\0" in text:
        raise ValueError("Invalid or oversized prompt")
    return text


def user_item(text, client=None):
    """Persist the public text projection; attachment paths/bytes stay private."""
    if not isinstance(text, str) or "\0" in text:
        raise ValueError("Invalid user message text")
    if client is not None and (not isinstance(client, str) or not client or len(client) > 256):
        raise ValueError("Invalid client message ID")
    return {
        "type": "userMessage",
        "id": uid(),
        "clientId": client,
        "content": [{"type": "text", "text": text, "text_elements": []}],
    }


def basic(profile, method, params, status, default_effort=None):
    root = profile.root
    if method == "modelProvider/list":
        return dict(
            canChangeDefault=False,
            defaultProviderId=profile.model_provider,
            data=[
                dict(
                    id=profile.model_provider,
                    name="AI Gateway"
                    if profile.luna_responses
                    else ADAPTERS[profile.kind].label,
                    baseUrl=None,
                    canEdit=False,
                    settings={
                        "type": "customGateway",
                        "auth": {"mode": "externallyConfigured"},
                    },
                )
            ],
        )
    if method == "modelProvider/capabilities/read":
        return {"imageGeneration": False, "webSearch": False}
    if method == "collaborationMode/list":
        return {
            "data": [
                dict(
                    name="Default",
                    mode="default",
                    model=profile.default,
                    reasoning_effort=profile.choice().effort(default_effort),
                )
            ]
        }
    if method in NEUTRAL:
        return NEUTRAL[method]
    if method == "initialize":
        return dict(
            userAgent=f"agent-gateway/{COMPAT_VERSION}",
            codexHome=str(root),
            platformFamily="unix",
            platformOs="linux" if sys.platform == "linux" else "macos",
        )
    if method == "model/list":
        return page(published_models(profile, default_effort), params)
    if method == "config/read":
        return {
            "config": {
                "model": profile.default,
                "model_provider": profile.model_provider,
                **({"desktop": {"show-context-window-usage": True}} if profile.kind == "pi" else {}),
                # SQLite history does not use Codex rollout migration jobs.
                "features": {"local_thread_store_compression": False},
                "service_tier": None,
                **mobile_approval.config_view(profile.mobile_approval),
                "model_reasoning_effort": profile.choice().effort(default_effort),
            },
            "origins": {},
            "layers": None,
        }
    if method == "remoteControl/status/read":
        return dict(
            status=status.get("status", "disabled"),
            installationId=status.get("installationId", ""),
            environmentId=status.get("environmentId"),
            serverName=profile.label,
        )
    if method in {"environment/status", "environment/info"}:
        if params.get("environmentId") not in (
            None,
            "local",
            status.get("environmentId"),
        ):
            raise ValueError("Unknown host")
        if method == "environment/status":
            return {"status": "ready"}
        return {"cwd": root.as_uri(), "shell": {"name": "sh", "path": "/bin/sh"}}
    if method == "project/list":
        return {"data": [project(profile)], "nextCursor": None}
    if method == "project/read":
        if params.get("projectId", params.get("id")) != project_id(profile):
            raise ValueError("Unknown project")
        return {"project": project(profile)}
    raise NotImplementedError
