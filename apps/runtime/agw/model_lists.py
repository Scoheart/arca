"""Parse public model listings from native CLIs without trusting diagnostic text."""

import json
import re

from .models import LEVELS, Model, default_level, publishable_slug

# CSI and OSC sequences can occur even when a CLI writes to a pipe.
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
PROVIDER = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
MODEL_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+@-]{0,190}\Z")
GROK = re.compile(r"grok-[A-Za-z0-9][A-Za-z0-9._-]{0,120}\Z")
PI_ROW = re.compile(
    r"^\s*([a-z0-9][a-z0-9._-]*)\s{2,}(\S+)\s{2,}(\S+)\s{2,}"
    r"(\S+)\s{2,}(yes|no)\s{2,}(yes|no)\s*$",
    re.I,
)
PATH_ROOTS = frozenset(
    {
        "users",
        "home",
        "private",
        "tmp",
        "var",
        "etc",
        "usr",
        "opt",
        "applications",
        "volumes",
        "dev",
        "root",
        "system",
        "library",
    }
)
SECRET_PREFIX = re.compile(
    r"^(?:sk-|gh[pousr]_|github_pat_|fk-|xai-[A-Za-z0-9]{16})", re.I
)


def model_id(value):
    if not publishable_slug(value) or SECRET_PREFIX.match(value):
        return False
    parts = value.split("/")
    if len(parts) < 2 or not PROVIDER.fullmatch(parts[0]) or parts[0] in PATH_ROOTS:
        return False
    return all(
        MODEL_PART.fullmatch(p) and not SECRET_PREFIX.match(p) for p in parts[1:]
    )


def safe_slug(key):
    return (
        publishable_slug(key)
        and not SECRET_PREFIX.match(key)
        and ("/" not in key or model_id(key))
    )


def display_name(value, fallback):
    if (
        isinstance(value, str)
        and len(value) <= 100
        and re.fullmatch(r"[\w .()+-]+", value, re.UNICODE)
        and value == value.strip()
        and not any(SECRET_PREFIX.match(part) for part in value.split())
    ):
        return value
    return fallback


def parse_models(kind: str, output: str) -> tuple[Model, ...]:
    if not isinstance(output, str) or not output or len(output) > 16_000_000:
        return ()
    text = ANSI.sub("", output).replace("\r\n", "\n").replace("\r", "\n")
    result = {}

    def add(key, name=None, efforts=()):
        default = default_level(efforts)
        entry = Model(key, display_name(name, key), key, efforts, default)
        previous = result.get(key)
        if previous is None or len(entry.efforts) > len(previous.efforts):
            result[key] = entry

    if kind == "pi":
        header_seen = False
        for line in text.splitlines():
            if re.fullmatch(
                r"\s*provider\s+model\s+context\s+max-out\s+thinking\s+images\s*",
                line,
                re.I,
            ):
                header_seen = True
                continue
            row = PI_ROW.fullmatch(line) if header_seen else None
            if not row:
                continue
            key = row[1] + "/" + row[2]
            if model_id(key):
                # The boolean thinking column does not enumerate effort levels.
                add(key)
    elif kind in ("opencode", "kilo"):
        # --verbose prints a model ID followed by its JSON metadata. Plain
        # output contains just the same ID. Consume whole JSON objects so
        # nested strings and fields can never be interpreted as model rows.
        decoder = json.JSONDecoder()
        offset = 0
        while offset < len(text):
            end = text.find("\n", offset)
            if end < 0:
                end = len(text)
            line = text[offset:end].strip()
            offset = end + 1
            if not model_id(line):
                continue
            following = offset
            while following < len(text) and text[following] in " \t\n":
                following += 1
            if following < len(text) and text[following] == "{":
                try:
                    meta, consumed = decoder.raw_decode(text, following)
                except (ValueError, RecursionError):
                    continue
                offset = consumed
                if not isinstance(meta, dict):
                    continue
                provider, _, native = line.partition("/")
                if meta.get("providerID") != provider or meta.get("id") != native:
                    continue
                if meta.get("disabled") is True:
                    continue
                variants = meta.get("variants")
                efforts = tuple(
                    level
                    for level in LEVELS
                    if isinstance(variants, dict)
                    and isinstance(variants.get(level), dict)
                    and variants[level].get("disabled") is not True
                )
                add(line, meta.get("name"), efforts)
            else:
                add(line)
    elif kind == "grok":
        lowered = text.lower()
        if any(
            marker in lowered
            for marker in (
                "not authenticated",
                "not logged",
                "login required",
                "sign in",
                "unauthorized",
                "authentication required",
                "error:",
                "failed to",
            )
        ):
            return ()
        default = None
        in_list = False
        for line in text.splitlines():
            line = line.strip()
            m = re.fullmatch(r"Default model:\s*(\S+)", line, re.I)
            if m and GROK.fullmatch(m[1]):
                default = m[1]
            elif re.fullmatch(r"Available models:\s*", line, re.I):
                in_list = True
            elif in_list:
                m = re.fullmatch(r"([*-])\s+(\S+)(?:\s+\(default\))?", line)
                if m and GROK.fullmatch(m[2]):
                    add(m[2])
                    if m[1] == "*" and default is None:
                        default = m[2]
        ordered = sorted(result.values(), key=lambda x: (x.id.casefold(), x.id))
        if default in result:
            ordered = [result[default], *(m for m in ordered if m.id != default)]
        return tuple(ordered)
    return tuple(sorted(result.values(), key=lambda x: (x.id.casefold(), x.id)))
