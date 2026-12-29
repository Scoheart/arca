"""Local Strata Nano picker. Budgets are soft thought limits, not output limits."""

# The native dialect accepts low/high/max. Zero asks the controller for its
# automatic budget; it must not be interpreted as disabling reasoning.
PRESETS = {
    "low": ("low", 1024),
    "medium": ("high", 2048),
    "high": ("high", 3072),
    "xhigh": ("max", 4608),
    "max": ("max", 0),
}
PI_MODEL = "windows/mistral-5-nano"
CHAT_MODEL = "mistral-5-nano"


def validate(profile, key, spec):
    if spec.get("strata_reasoning") is not True or any(
        k in spec for k in ("efforts", "thinking_budgets", "context_window")
    ):
        raise ValueError("Invalid Strata model capabilities")
    if profile.kind == "pi" and key == PI_MODEL:
        return
    opts = profile.options
    if (
        profile.kind == "freehand" and key == CHAT_MODEL
        and opts.get("provider") == "openai-chat"
        and opts.get("api_base") == "http://127.0.0.1:18765/v1"
        and opts.get("context_window") == 262144
        and opts.get("max_output_tokens") == 8192
    ):
        return
    raise ValueError("Strata reasoning requires the local Nano model")


def request_options(ctx):
    spec = ctx.options.get("model_capabilities", {}).get(ctx.model, {})
    if spec.get("strata_reasoning") is not True:
        return None
    level = ctx.options.get("_effort") or spec.get("default_effort", "low")
    if level not in PRESETS:
        raise ValueError("Unsupported reasoning effort")
    effort, budget = PRESETS[level]
    return {"reasoning_effort": effort, "reasoning_budget_tokens": budget}


def description(profile, key, level):
    spec = profile.options.get("model_capabilities", {}).get(key, {})
    if spec.get("strata_reasoning") is True and level in PRESETS:
        effort, budget = PRESETS[level]
        return f"{level.capitalize()} · {effort} · {budget or 'auto'}"
    return level.capitalize()
