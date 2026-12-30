"""Resolve a Freehand host's explicit Agent Gateway model binding."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import uuid
from urllib.parse import urlsplit

from .api_paths import MODEL_BASE, MODEL_ROOT, MODEL_ORIGIN
from .backend import LoginRequired

GATEWAY_BASE = MODEL_BASE
PROTOCOLS = {
    "openai-responses": ("openai-responses", MODEL_ROOT + "/responses"),
    "openai-completions": ("openai-chat", MODEL_ROOT + "/chat/completions"),
}


def _workspace() -> Path:
    if os.environ.get("GATEWAY_HOME"):
        return Path(os.environ["GATEWAY_HOME"]).expanduser()
    if os.environ.get("AGW_HOME"):
        return Path(os.environ["AGW_HOME"]).expanduser() / "workspace"
    return Path.home() / ".agent-gateway/workspace"


def _private_root() -> Path:
    if os.environ.get("GATEWAY_HOME"):
        return Path(os.environ["GATEWAY_HOME"]).expanduser()
    if os.environ.get("AGW_HOME"):
        return Path(os.environ["AGW_HOME"]).expanduser()
    return Path.home() / ".agent-gateway"


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def _read_private_json(path: Path) -> dict:
    workspace = _workspace()
    try:
        relatives = path.relative_to(workspace).parts
    except ValueError:
        raise ValueError("outside workspace") from None
    directory = _private_root()
    if not directory.is_relative_to(Path.home()) and os.environ.get("GATEWAY_HOME") is None:
        raise ValueError("invalid private root")
    for part in (*workspace.relative_to(directory).parts, *relatives[:-1]):
        if part:
            directory = directory / part
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or directory.is_symlink()
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("unsafe private directory")
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or path.is_symlink()
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("unsafe private file")
    value = json.loads(path.read_text(), object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("invalid private object")
    return value


def gateway_profile(host_id: str) -> tuple[str, str, str, str, dict, dict]:
    """Return a bound profile and provider after validating its exact route."""
    workspace = _workspace()
    bindings = _read_private_json(workspace / "remote-bindings.json").get("bindings")
    profile_id = bindings.get(host_id) if isinstance(bindings, dict) else None
    if not isinstance(profile_id, str) or not profile_id:
        raise ValueError("unbound host")
    registry = _read_private_json(workspace / "assets/models/registry.json")
    profile = registry["profiles"][profile_id]
    provider_id = profile["provider_id"]
    provider = registry["providers"][provider_id]
    protocol_name = profile["protocol"]
    if protocol_name not in PROTOCOLS:
        raise ValueError("unsupported protocol")
    base = provider["base_url"]
    endpoint = provider["protocols"][protocol_name]["endpoint_path"]
    base_url = urlsplit(base)
    if (not isinstance(base, str) or not isinstance(endpoint, str)
            or base_url.scheme != "https" or base_url.hostname != "ai-gateway.scoheart.com"
            or base_url.port is not None or base_url.username is not None or base_url.password is not None
            or base_url.query or base_url.fragment or "%" in base_url.path or "%" in endpoint
            or not endpoint.startswith("/") or "?" in endpoint or "#" in endpoint or "\\" in endpoint):
        raise ValueError("unsafe endpoint")
    base_path = "/" + base_url.path.strip("/") if base_url.path.strip("/") else ""
    composed = endpoint if base_path and (endpoint == base_path or endpoint.startswith(base_path + "/")) else base_path + endpoint
    expected = GATEWAY_BASE + ("/responses" if protocol_name == "openai-responses" else "/chat/completions")
    target = urlsplit(MODEL_ORIGIN + composed)
    if target.scheme != "https" or target.hostname != "ai-gateway.scoheart.com" or target.path != urlsplit(expected).path:
        raise ValueError("wrong destination")
    credential = provider["credential"]
    revision = credential["revision"]
    if (credential["kind"] != "keychain" or credential["store_id"] != "keychain"
            or not isinstance(revision, str) or str(uuid.UUID(revision)) != revision
            or credential["locator"] != revision
            or credential["service"] != "com.scoheart.agent-gateway.provider-credential." + revision):
        raise ValueError("invalid credential reference")
    return profile_id, provider_id, protocol_name, profile["model"], profile, provider


def read_gateway_key(host_id: str, protocol_name: str, model: str, api_base: str) -> str:
    """Read the credential for one explicit host-to-new-profile binding."""
    try:
        if not isinstance(host_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", host_id):
            raise ValueError()
        if protocol_name not in PROTOCOLS or api_base != GATEWAY_BASE:
            raise ValueError()
        worker_provider, endpoint_path = PROTOCOLS[protocol_name]
        _, provider_id, profile_protocol, profile_model, _, provider = gateway_profile(host_id)
        if (profile_protocol != protocol_name or profile_model != model
                or worker_provider != ("openai-responses" if protocol_name == "openai-responses" else "openai-chat")):
            raise ValueError()
        credential = provider["credential"]
        revision = credential["revision"]
        raw = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", credential["service"], "-a", revision, "-w"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=10,
        ).stdout
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if (not isinstance(envelope, dict)
                or set(envelope) != {"providerID", "protocolName", "destination", "secret"}
                or envelope["providerID"] != provider_id
                or envelope["protocolName"] != protocol_name
                or envelope["destination"] != GATEWAY_BASE + ("/responses" if protocol_name == "openai-responses" else "/chat/completions")
                or not isinstance(envelope["secret"], str)
                or not envelope["secret"] or not envelope["secret"].isascii()
                or not envelope["secret"].isprintable() or any(c.isspace() for c in envelope["secret"])):
            raise ValueError()
        return envelope["secret"]
    except (OSError, TypeError, AttributeError, ValueError, KeyError, UnicodeError,
            json.JSONDecodeError, subprocess.SubprocessError):
        raise LoginRequired() from None


def binding_status(host_id: str, required_model: str, required_protocol: str) -> dict:
    """Return safe model metadata for Remote's chooser, never credentials."""
    try:
        profile_id, _, protocol_name, model, _, _ = gateway_profile(host_id)
        bound = model == required_model and protocol_name == required_protocol
        return {"bound": bound, "profileId": profile_id if bound else None,
                "requiredModel": required_model, "requiredProtocol": required_protocol}
    except (OSError, TypeError, AttributeError, ValueError, KeyError, json.JSONDecodeError):
        return {"bound": False, "requiredModel": required_model, "requiredProtocol": required_protocol}
