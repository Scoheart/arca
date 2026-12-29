"""One model contract for the picker, stored selections and native workers."""

from __future__ import annotations

from dataclasses import dataclass
import re

from . import mobile_approval
from .catalog import ADAPTERS, LEVELS, STANDARD_LEVELS
from .diagnostics import flag
from .gateway_contracts import OPENAI_ROUTES, GATEWAY_PROVIDER

LUNA_ROUTE = OPENAI_ROUTES["openai/gpt-6-luna"].route
LUNA_MODEL = LUNA_ROUTE.removeprefix("openai/")
LUNA_PROVIDER = GATEWAY_PROVIDER

# These are implementation limits, not model capabilities. A model must
# separately advertise each level through discovery or the local allowlist.
TRANSPORT_LEVELS = {key: adapter.models.levels for key, adapter in ADAPTERS.items()}


def default_level(levels, preferred=None):
    if preferred in levels:
        return preferred
    return "medium" if "medium" in levels else next(iter(levels), None)


def valid_id(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 250
        and not value.startswith("-")
        and value == value.strip()
        and value.isprintable()
        and "://" not in value
    )


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    native: str
    efforts: tuple[str, ...] = ()
    default_effort: str | None = None
    variants: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if (
            not valid_id(self.id)
            or not valid_id(self.name)
            or (self.native and not valid_id(self.native))
            or len(set(self.efforts)) != len(self.efforts)
            or any(v not in LEVELS for v in self.efforts)
            or (
                self.default_effort not in self.efforts
                if self.efforts
                else self.default_effort is not None
            )
            or self.variants
            and (
                tuple(k for k, _ in self.variants) != self.efforts
                or not all(valid_id(v) for _, v in self.variants)
            )
        ):
            raise ValueError("Invalid model capabilities")

    def effort(self, value):
        if value is None:
            return self.default_effort
        # The schema requires a default even for a non-adjustable model.
        if not self.efforts and value == "none":
            return None
        if value not in self.efforts:
            raise ValueError("Unsupported reasoning effort")
        return value

    def route(self, effort):
        level = self.effort(effort)
        if self.variants:
            return dict(self.variants)[level], None
        return self.native, level


def thinking_levels(profile, spec):
    """Opt in per model to the local server's explicit thinking budget API."""
    from .linux_worker import local_port

    options = profile.options
    budgets = spec["thinking_budgets"]
    limit = options.get("max_output_tokens")
    if (
        profile.kind != "freehand"
        or options.get("auth") != "none"
        or "api_key_env" in options
        or "efforts" in spec
        or not isinstance(budgets, dict)
        or not budgets
        or budgets.keys() - set(STANDARD_LEVELS)
        or type(limit) is not int
        or limit <= 0
    ):
        raise ValueError("Invalid local thinking budgets")
    local_port(options)
    levels = [k for k in STANDARD_LEVELS if k in budgets]
    previous = -1
    for key in levels:
        value = budgets[key]
        if (
            type(value) is not int
            or not previous < value < limit
            or (value == 0) != (key == "none")
        ):
            raise ValueError("Invalid local thinking budgets")
        previous = value
    return levels


def configured(profile, raw, first):
    automatic = raw in ("", profile.kind + "/default")
    key = profile.kind + "/default" if automatic else raw
    native = "" if automatic else raw
    name = "自动选择" if automatic else key
    if profile.kind == "echo":
        name = "Echo"
    options = profile.options
    if first and options.get("model_display_name"):
        name = options["model_display_name"]
    if profile.luna_responses:
        route = OPENAI_ROUTES[LUNA_ROUTE]
        return Model(
            LUNA_MODEL,
            options.get("model_display_name") or "GPT-6 Luna",
            LUNA_ROUTE,
            route.efforts,
            "medium",
        )
    declarations = options.get("model_capabilities", {})
    if not isinstance(declarations, dict):
        raise ValueError("Invalid model capabilities")
    spec = declarations.get(key, {})
    if not isinstance(spec, dict):
        raise ValueError("Invalid model capabilities")
    name = spec.get("display_name", name)
    if name == profile.label:
        name = "自动选择" if automatic else key
    if "strata_reasoning" in spec:
        from .strata_effort import PRESETS, validate
        validate(profile, key, spec)
        return Model(key, name, native, tuple(PRESETS), spec.get("default_effort", "low"))
    budgeted = "thinking_budgets" in spec
    if "context_window" in spec and (
        not budgeted
        or type(spec["context_window"]) is not int
        or type(options.get("max_output_tokens")) is not int
        or spec["context_window"] <= options["max_output_tokens"]
    ):
        raise ValueError("Invalid local model context window")
    levels = thinking_levels(profile, spec) if budgeted else spec.get("efforts", [])
    if not isinstance(levels, list) or not all(isinstance(x, str) for x in levels):
        raise ValueError("Invalid model capabilities")
    supported = TRANSPORT_LEVELS.get(profile.kind, ())
    if (
        any(x not in supported for x in levels)
        or levels
        and (
            automatic
            or profile.kind == "freehand"
            and not budgeted
            and options.get("provider") != "openai-responses"
        )
    ):
        raise ValueError("Unsupported reasoning effort")
    default = spec.get("default_effort", default_level(levels))
    return Model(key, name, native, tuple(levels), default)


def build_catalog(profile):
    raw = profile.models
    if (
        raw == ("",)
        and profile.kind in {"opencode", "kilo", "freehand"}
        and profile.options.get("model")
    ):
        raw = (profile.options["model"],)
    if raw == ("",) and profile.discovered:
        entries = profile.discovered
    else:
        declarations = profile.options.get("model_capabilities", {})
        if not isinstance(declarations, dict) or any(
            k not in raw
            or not k
            or not isinstance(spec, dict)
            or spec.keys()
            - {"display_name", "efforts", "default_effort", "thinking_budgets", "context_window", "strata_reasoning"}
            for k, spec in declarations.items()
        ):
            raise ValueError("Invalid model capabilities")
        entries = tuple(configured(profile, key, i == 0) for i, key in enumerate(raw))
    result = {entry.id: entry for entry in entries}
    if not result or len(result) != len(entries):
        raise ValueError("Invalid model capabilities")
    return result


def select(profile, value=None):
    if value is None:
        value = profile.preferred or next(iter(profile.catalog))
    if not isinstance(value, str):
        raise ValueError("Model not published for this host")
    if profile.luna_responses and value in (LUNA_ROUTE, "Mac · Freehand"):
        value = LUNA_MODEL
    if value == "" or (
        value == profile.kind + "/default" and value not in profile.catalog
    ):
        # Older clients save this placeholder. Never forward it as a real ID.
        value = profile.preferred or next(iter(profile.catalog))
    try:
        return profile.catalog[value]
    except KeyError:
        raise ValueError("Model not published for this host") from None


def object_field(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError()
    return value


def preference_fields(profile, method, params):
    """Validate the model picker and optional host-enabled approval preferences."""
    batch = method == "config/batchWrite"
    edits = params.get("edits") if batch else [params]
    if not isinstance(edits, list) or not edits:
        raise ValueError("Malformed picker edit")
    fields = {}
    policy_keys = set()
    for edit in edits:
        if (
            not isinstance(edit, dict)
            or not isinstance(edit.get("keyPath"), str)
            or "value" not in edit
        ):
            raise ValueError("Malformed picker edit")
        key, value = edit["keyPath"], edit["value"]
        if key in fields:
            flag("duplicate")
            if fields[key] != value:
                raise ValueError("Conflicting picker edits")
        if key == "model":
            flag("model")
        elif key == "model_reasoning_effort":
            flag("effort")
        elif key == "model_provider":
            flag(
                "providerEcho"
                if value == profile.model_provider
                else "providerReset"
                if value in (None, "")
                else "providerDefault"
                if value == "openai"
                else "providerOther"
            )
        elif key == "service_tier":
            flag("tierReset" if value is None else "tierOther")
        elif key == "profile":
            flag("profile")
        elif key.startswith("profiles."):
            flag("profileScoped")
        elif key.startswith(
            ("model_", "model.", "modelProvider", "reasoning", "plan_mode_")
        ):
            flag("modelOption")
        elif key.startswith(("approval", "sandbox", "permission")) or (
            key == "default_permissions" and profile.mobile_approval is not None
        ):
            flag("executionPolicy")
            policy_keys.add(key)
        else:
            flag("other")
        fields[key] = value

    # An explicit published selection can arrive alongside resets of the
    # client's own defaults. Never persist or forward a provider or profile.
    picking = batch and valid_id(fields.get("model"))
    # Only opt-in Linux Freehand hosts accept the three mobile modes.
    # Other backends retain the original read-only execution policy.
    mode = None
    if policy_keys and profile.mobile_approval is not None:
        if policy_keys - mobile_approval.CONFIG_KEYS:
            raise ValueError("Unsupported setting")
        mode = mobile_approval.from_config(fields, profile.mobile_approval)
        for key in policy_keys:
            del fields[key]
    elif policy_keys:
        if not (picking and "model_reasoning_effort" in fields):
            raise ValueError("Cannot change execution policy")
        for key in policy_keys:
            del fields[key]
        flag("policyIgnored")
    if "model_provider" in fields:
        provider = fields.pop("model_provider")
        if provider != profile.model_provider and not (
            picking and provider in (None, "", "openai")
        ):
            raise ValueError("Cannot change model provider")
    if fields.pop("service_tier", None) is not None:
        raise ValueError("Unsupported service tier")
    if picking:
        for key in (
            "profile",
            "plan_mode_reasoning_effort",
            "model_reasoning_summary",
            "model_verbosity",
            "model_context_window",
            "model_auto_compact_token_limit",
        ):
            if fields.get(key) is None:
                fields.pop(key, None)
    for key in fields:
        if key not in ("model", "model_reasoning_effort"):
            if key.startswith("profiles."):
                raise ValueError("Unsupported profile setting")
            if key.startswith(("model_", "model.", "modelProvider", "reasoning")):
                raise ValueError("Unsupported model setting")
            raise ValueError("Unsupported setting")
    if mode is not None:
        fields["mobile_approval"] = mode
    return fields


def selection_effort(item, value, previous, previous_level):
    # A picker can carry the old slider position across models. Only normalize
    # the exact old setting on a switch. Arbitrary unsupported values still fail.
    if (
        item.id != previous
        and value not in item.efforts
        and value == (previous_level or "none")
    ):
        flag("levelReset")
        return item.default_effort
    return item.effort(value)


def requested(profile, params, *, current=None, effort=None):
    """Select the model first, then validate the effort against that model."""
    mode = object_field(params.get("collaborationMode"))
    settings = object_field(mode.get("settings"))
    config = object_field(params.get("config"))
    raw = next(
        (
            value
            for value in (
                params.get("model"),
                config.get("model"),
                settings.get("model"),
            )
            if value is not None
        ),
        None,
    )
    item = select(profile, raw if raw is not None else current)
    target = next(
        (
            value
            for value in (
                params.get("effort"),
                params.get("reasoningEffort"),
                config.get("model_reasoning_effort"),
                settings.get("reasoning_effort"),
                settings.get("reasoningEffort"),
            )
            if value is not None
        ),
        None,
    )
    if target is None and item.id == (current or profile.default):
        target = effort
    return item.id, selection_effort(item, target, current or profile.default, effort)


def publishable_slug(value):
    """For external catalogs accept only a single, bounded provider/model token."""
    return (
        valid_id(value)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/+@-]*", value) is not None
    )
