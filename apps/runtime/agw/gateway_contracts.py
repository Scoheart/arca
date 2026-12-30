"""Shared, deliberately small contracts for known Scoheart Gateway models.

This module contains protocol facts only. It never discovers or enables models.
"""

from dataclasses import dataclass

from .api_paths import MODEL_BASE
from .catalog import STANDARD_LEVELS


@dataclass(frozen=True)
class OpenAIRoute:
    route: str
    api: str
    efforts: tuple[str, ...]
    off_value: str | None


_EFFORTS = STANDARD_LEVELS
OPENAI_ROUTES = {
    "openai/gpt-6.3-astra": OpenAIRoute(
        "openai/gpt-6.3-astra", "openai-responses", _EFFORTS, None
    ),
    "openai/gpt-6-luna": OpenAIRoute(
        "openai/gpt-6-luna", "openai-responses", _EFFORTS, "none"
    ),
    "openai/gpt-6.1-terra": OpenAIRoute(
        "openai/gpt-6.1-terra", "openai-responses", _EFFORTS, "none"
    ),
}
PI_APIS = frozenset({"openai-completions", "openai-responses"})
GATEWAY_PROVIDER = "scoheart-ai-gateway"
GATEWAY_BASE_URL = MODEL_BASE
FREEHAND_RESPONSES_ROUTES = frozenset({"openai/gpt-6-luna"})
GROK_GATEWAY_MODELS = {
    "scoheart-gateway-luna": {
        "model": "openai/gpt-6-luna",
        "base_url": "http://127.0.0.1:18852/v1",
    }
}


def expected_pi_model(model: str) -> dict:
    """Mergeable Pi model declaration fields, excluding provider/endpoint data."""
    route = OPENAI_ROUTES.get(model)
    if route is None:
        raise ValueError("Unknown Gateway model route")
    thinking_map = {
        "off": route.off_value,
        "minimal": None,
        **{level: level for level in route.efforts if level != "none"},
    }
    return {
        "id": route.route,
        "api": route.api,
        "reasoning": True,
        "thinkingLevelMap": thinking_map,
    }


def is_gateway_route(model: object, api_base: object) -> bool:
    return isinstance(model, str) and model in OPENAI_ROUTES and api_base == GATEWAY_BASE_URL


def validate_pi_models(data: object) -> list[dict]:
    """Summarize an explicitly supplied Pi models.json without returning secrets."""
    if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
        return [{"status": "invalid", "reason": "providers"}]
    provider = data["providers"].get(GATEWAY_PROVIDER)
    if not isinstance(provider, dict) or provider.get("baseUrl") != GATEWAY_BASE_URL:
        return [{"status": "unverified", "reason": "endpoint"}]
    provider_api, models = provider.get("api"), provider.get("models")
    if not isinstance(models, list):
        return [{"status": "invalid", "reason": "models"}]
    results = []
    unknown = 0
    for model in models:
        if not isinstance(model, dict) or not isinstance(model.get("id"), str):
            unknown += 1
            continue
        ident = model["id"]
        route = OPENAI_ROUTES.get(ident)
        if route is None:
            unknown += 1
            continue
        differences = []
        api = model.get("api", provider_api)
        if api != route.api:
            differences.append("api")
        if model.get("reasoning") is not True:
            differences.append("reasoning")
        expected_map = expected_pi_model(ident)["thinkingLevelMap"]
        if model.get("thinkingLevelMap") != expected_map:
            differences.append("thinkingLevelMap")
        params = model.get("samplingParams")
        by_level = model.get("samplingParamsByThinkingLevel")
        params = params if isinstance(params, dict) else {}
        by_level = by_level if isinstance(by_level, dict) else {}
        overrides = set()
        for level, wire_value in expected_map.items():
            effective = dict(params)
            extra = by_level.get(level)
            if isinstance(extra, dict):
                effective.update(extra)
            reason = effective.get("reasoning")
            nested = reason.get("effort") if isinstance(reason, dict) else None
            if "reasoning_effort" in effective:
                overrides.add("samplingParams.reasoning_effort")
            if isinstance(reason, dict) and "effort" in reason and nested != wire_value:
                overrides.add("samplingParams.reasoning.effort")
        remove = sorted(overrides)
        api = api if api in PI_APIS else "unsupported"
        results.append({
            "model": ident,
            "status": "mismatch" if differences or remove else "ok",
            "api": api,
            "differences": differences,
            "remove": remove,
        })
    if unknown:
        results.append({"status": "unverified", "reason": "model", "count": unknown})
    return results


def validate_grok_config(data: object) -> list[dict]:
    """Audit only the exact known local Grok model without exposing its URL."""
    if not isinstance(data, dict) or not isinstance(data.get("model"), dict):
        return [{"status": "unverified", "reason": "config"}]
    results = []
    for name, expected in GROK_GATEWAY_MODELS.items():
        spec = data["model"].get(name)
        if not isinstance(spec, dict):
            continue
        if spec.get("model") != expected["model"] or spec.get("base_url") != expected["base_url"]:
            results.append({"status": "unverified", "reason": "endpoint"})
            continue
        backend = spec.get("api_backend")
        route = OPENAI_ROUTES[expected["model"]]
        expected_backend = "responses" if route.api == "openai-responses" else None
        results.append({
            "model": expected["model"],
            "status": "ok" if backend == expected_backend else "mismatch",
            "api": backend if backend in {"responses", "chat_completions"} else "unsupported",
            "differences": [] if backend == expected_backend else ["api_backend"],
        })
    return results or [{"status": "unverified", "reason": "profile"}]
