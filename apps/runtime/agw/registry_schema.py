"""Descriptive identities only. No executable or model policy comes from metadata."""
from dataclasses import dataclass
import re
from types import MappingProxyType


@dataclass(frozen=True)
class BackendIdentity:
    agent: str
    label: str


def decode_backends(rows):
    if not isinstance(rows, dict) or not rows:
        raise ValueError("Missing Registry backends")
    result, seen = {}, set()
    for kind, row in rows.items():
        if not isinstance(row, dict) or set(row) != {"agent", "label"}:
            raise ValueError("Invalid Registry backend metadata")
        key, label = row["agent"], row["label"]
        if (
            not all(isinstance(x, str) and re.fullmatch("[a-z0-9][a-z0-9_-]*", x) for x in (kind, key))
            or kind == "echo" or key in seen
            or not isinstance(label, str) or not label.strip() or len(label) > 120 or not label.isprintable()
        ):
            raise ValueError("Invalid Registry identity")
        seen.add(key)
        result[kind] = BackendIdentity(key, label)
    return MappingProxyType(result)
