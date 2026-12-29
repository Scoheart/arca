"""Local backend registry. Only these adapters can be constructed by a profile."""

from dataclasses import dataclass
from importlib import import_module
from typing import Literal

from .registry import BACKENDS
from .registry_schema import BackendIdentity


LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
STANDARD_LEVELS = tuple(level for level in LEVELS if level != "minimal")


@dataclass(frozen=True)
class ModelSource:
    """Local listing mechanism and upper bound on what the worker can apply."""

    method: Literal[
        "manual", "env", "sdk", "rpc", "opencode", "pi", "antigravity", "grok"
    ]
    args: tuple[str, ...] = ()
    levels: tuple[str, ...] = ()
    keep_automatic: bool = False


MANUAL = ModelSource("manual")
OPENCODE = ModelSource("opencode", ("models", "--verbose"), LEVELS, keep_automatic=True)
SDK = ModelSource("sdk", levels=("low", "medium", "high", "xhigh", "max"))


@dataclass(frozen=True)
class Adapter:
    command: str
    identity: BackendIdentity | None
    module: str
    worker: str
    models: ModelSource
    read_only: bool = False
    bundled: str | None = None
    # Allow a new model on an existing session only where native resume accepts it.
    resume_with_model: bool = False
    effort_at_launch: bool = False

    @property
    def label(self):
        return self.identity.label if self.identity else "Echo"

    @property
    def agent_id(self):
        return self.identity.agent if self.identity else None


ADAPTERS = {
    "opencode": Adapter(
        "opencode", BACKENDS["opencode"], "native", "OpenCode", OPENCODE, resume_with_model=True
    ),
    "freehand": Adapter(
        "freehand",
        BACKENDS["freehand"],
        "native",
        "Freehand",
        ModelSource("env", ("OPENAI_MODEL",), STANDARD_LEVELS),
    ),
    "kimi": Adapter("kimi", BACKENDS["kimi"], "native", "Kimi", MANUAL),
    "claude": Adapter(
        "claude",
        BACKENDS["claude"],
        "cli_backends",
        "SDKBackend",
        SDK,
        bundled="@anthropic-ai/claude-agent-sdk-darwin-{arch}/claude",
    ),
    "qoder": Adapter(
        "qodercli",
        BACKENDS["qoder"],
        "cli_backends",
        "SDKBackend",
        MANUAL,
        bundled="@qoder-ai/qodercli/bundle/qodercli.js",
    ),
    "codebuddy": Adapter(
        "codebuddy",
        BACKENDS["codebuddy"],
        "cli_backends",
        "SDKBackend",
        ModelSource("sdk"),
        bundled="@tencent-ai/agent-sdk/cli/dist/codebuddy-headless.js",
    ),
    "pi": Adapter(
        "pi",
        BACKENDS["pi"],
        "cli_backends",
        "Pi",
        ModelSource("pi", ("--list-models",), LEVELS, keep_automatic=True),
        read_only=True,
    ),
    "gemini": Adapter(
        "gemini",
        BACKENDS["gemini"],
        "cli_backends",
        "Gemini",
        ModelSource("env", ("GEMINI_MODEL",)),
        read_only=True,
    ),
    "antigravity": Adapter(
        "agy",
        BACKENDS["antigravity"],
        "cli_backends",
        "Antigravity",
        ModelSource("antigravity", ("models",), STANDARD_LEVELS),
        read_only=True,
        resume_with_model=True,
        effort_at_launch=True,
    ),
    "droid": Adapter(
        "droid",
        BACKENDS["droid"],
        "droid",
        "Droid",
        ModelSource("rpc", levels=LEVELS, keep_automatic=True),
        bundled="@factory/cli-darwin-{arch}/bin/droid",
        resume_with_model=True,
    ),
    "copilot": Adapter(
        "copilot",
        BACKENDS["copilot"],
        "cli_backends",
        "Copilot",
        SDK,
        bundled="@github/copilot-sdk-darwin-{arch}/prebuilds/darwin-{arch}/copilot-runtime",
    ),
    "qwen": Adapter(
        "qwen",
        BACKENDS["qwen"],
        "messages",
        "Qwen",
        ModelSource("env", ("OPENAI_MODEL", "ANTHROPIC_MODEL")),
    ),
    "kilo": Adapter(
        "kilo", BACKENDS["kilo"], "native", "Kilo", OPENCODE, resume_with_model=True
    ),
    "grok": Adapter(
        "grok",
        BACKENDS["grok"],
        "messages",
        "Grok",
        ModelSource("grok", ("--no-auto-update", "models"), LEVELS),
        read_only=True,
    ),
    "cursor": Adapter(
        "cursor-agent", BACKENDS["cursor"], "native_vendor", "Cursor", MANUAL, read_only=True
    ),
    "amp": Adapter("amp", BACKENDS["amp"], "native_vendor", "Amp", MANUAL, read_only=True),
    "auggie": Adapter(
        "auggie", BACKENDS["auggie"], "native_vendor", "Auggie", MANUAL, read_only=True
    ),
    "codex": Adapter("codex", BACKENDS["codex"], "native_rpc", "Codex", MANUAL, read_only=True),
    "dsh": Adapter("dsh", BACKENDS["dsh"], "native_rpc", "DeepSeek", MANUAL, read_only=True),
    "cline": Adapter("cline", BACKENDS["cline"], "native_rpc", "Cline", MANUAL, read_only=True),
    "zcode": Adapter("zcode", BACKENDS["zcode"], "native_stream", "ZCode", MANUAL, read_only=True),
    "minimax": Adapter("mcode", BACKENDS["minimax"], "native_stream", "MiniMax", MANUAL, read_only=True),
    "junie": Adapter("junie", BACKENDS["junie"], "native_stream", "Junie", MANUAL, read_only=True),
    "goose": Adapter("goose", BACKENDS["goose"], "native_stream", "Goose", MANUAL, read_only=True),
    "vibe": Adapter("vibe", BACKENDS["vibe"], "native_stream", "Vibe", MANUAL, read_only=True),
    "kiro": Adapter("kiro-cli", BACKENDS["kiro"], "native_stream", "Kiro", MANUAL, read_only=True),
    "devin": Adapter("devin", BACKENDS["devin"], "native_stream", "Devin", MANUAL, read_only=True),
    "echo": Adapter("", None, "engine", "Echo", MANUAL),
}
READ_ONLY_PROJECTS = frozenset(k for k, spec in ADAPTERS.items() if spec.read_only)


def create(ctx):
    spec = ADAPTERS.get(ctx.agent)
    if not spec:
        raise ValueError("Unsupported CLI backend")
    worker = getattr(import_module("." + spec.module, __package__), spec.worker)
    return worker(ctx)
