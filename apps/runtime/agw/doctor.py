"""Credential-free, read-only profile inventory for `agrctl doctor`."""

from .catalog import ADAPTERS
from .gateway_contracts import is_gateway_route, OPENAI_ROUTES


def inspect_profiles(profiles: dict, enabled: set[str]) -> list[dict]:
    """Return one sanitized row per native kind, excluding private aliases/paths."""
    rows = []
    native = (kind for kind in ADAPTERS if kind != "echo")
    for kind in native:
        matches = [(name, p) for name, p in profiles.items() if p.kind == kind]
        active = [(name, p) for name, p in matches if name in enabled]
        if not matches:
            state, binding, available = "not-configured", "unknown", False
        else:
            bindings = {
                "explicit"
                if p.options.get("provider") and p.options.get("api_base")
                else "cli-self-managed"
                for _, p in matches
            }
            binding = next(iter(bindings)) if len(bindings) == 1 else "mixed"
            available = all(bool(p.command) for _, p in (active or matches))
            if active and not available:
                state = "error"
            elif active:
                state = "enabled"
            else:
                state = "disabled"
        row = {"kind": kind, "state": state, "binding": binding, "available": available}
        if kind == "freehand":
            bad_route = any(
                p.options.get("provider") != OPENAI_ROUTES[model].api
                for _, p in matches
                for model in (
                    p.models
                    if getattr(p, "models", ()) not in ((), ("",))
                    else (p.options.get("model", ""),)
                )
                if is_gateway_route(model, p.options.get("api_base"))
            )
            if bad_route:
                row["issue"] = "gateway-api-mismatch"
        rows.append(row)
    return rows
