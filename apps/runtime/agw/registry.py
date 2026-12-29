"""Pinned offline projection. Never contact a network or the user workspace at import."""
import json
from pathlib import Path
import re

from .registry_schema import decode_backends

_data = json.loads(Path(__file__).with_name("registry.json").read_bytes())
if (
    set(_data) != {"version", "ref", "sha256", "backends"}
    or _data["version"] != 1
    or not re.fullmatch("[a-f0-9]{40}", _data["ref"])
    or not re.fullmatch("[a-f0-9]{64}", _data["sha256"])
):
    raise ValueError("Invalid Runtime Registry projection")
REVISION = _data["ref"]
BACKENDS = decode_backends(_data["backends"])
