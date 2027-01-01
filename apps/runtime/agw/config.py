"""Only local configuration can select executables, project roots or providers."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import platform
import sys
import tomllib
from pathlib import Path
from dataclasses import dataclass
from functools import cached_property

from .api_paths import MODEL_BASE
from . import execution_environment, mobile_approval
from .backend import Context
from .catalog import ADAPTERS
from .models import Model, build_catalog, select, LUNA_PROVIDER, LUNA_ROUTE
from .workspace import PROTECTED, READ_ONLY_PROJECTS, allowed

BASE = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("AGW_HOME", "~/.agent-gateway")).expanduser().resolve()
SOCKET = HOME / "control.sock"
BINARY = BASE / "transport/target/debug/agw-transport"
DEFAULT_MAX_ACTIVE = 5
DEFAULT_MAX_ACTIVE_GLOBAL = 30


def mkdir(path):
    if path.is_relative_to(HOME):
        current = HOME
        for part in path.relative_to(HOME).parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("Unsafe state directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if path.is_symlink() or st.st_uid != os.getuid() or not stat.S_ISDIR(st.st_mode):
        raise ValueError("Unsafe state directory")
    path.chmod(0o700)
    return path


def init():
    mkdir(HOME)
    cfg = HOME / "config.toml"
    if not cfg.exists():
        root = mkdir(
            Path.home() / "AgentGateway-Playground"
            if "AGW_HOME" not in os.environ
            else HOME.parent / (HOME.name + "-playground")
        )
        template = (BASE / "config.example.toml").read_text()
        with cfg.open("x") as f:
            f.write(
                template.replace('"~/AgentGateway-Playground"', json.dumps(str(root)))
            )
    mkdir(HOME / "providers")
    return cfg


def binary_path(name):
    path = shutil.which(name) if name else None
    if not path:
        return ""
    # fnm_multishells directories disappear when the login shell exits.
    if "fnm_multishells" in path:
        return str(Path(path).parent.resolve() / Path(path).name)
    return path


def _trusted_executable(path, *, root):
    """Resolve only an installed executable below a fixed, trusted root.

    Every component is inspected with lstat before resolution so a replaced
    symlink cannot redirect the adapter outside its allowlisted location.
    """
    candidate = Path(path)
    root = Path(root)
    try:
        if not candidate.is_absolute() or not root.is_absolute():
            return ""
        candidate = Path(os.path.abspath(candidate))
        root = Path(os.path.abspath(root))
        if not candidate.is_relative_to(root):
            return ""
        parts = candidate.relative_to(root).parts
        current = root
        for part in (".", *parts[:-1]):
            if part != ".":
                current = current / part
            st = current.lstat()
            if (
                current.is_symlink()
                or not stat.S_ISDIR(st.st_mode)
                or st.st_uid not in (0, os.getuid())
                or st.st_mode & 0o022
            ):
                return ""
        st = candidate.lstat()
        if (
            candidate.is_symlink()
            or not stat.S_ISREG(st.st_mode)
            or st.st_uid not in (0, os.getuid())
            or st.st_mode & 0o022
            or not os.access(candidate, os.X_OK)
        ):
            return ""
        return str(candidate)
    except (OSError, ValueError):
        return ""


def _trusted_user_directory(path):
    """Return a fixed user-home runtime directory without following links."""
    home = Path.home()
    candidate = Path(os.path.abspath(path))
    try:
        if not candidate.is_relative_to(home):
            return ""
        current = home
        directories = [home]
        for part in candidate.relative_to(home).parts:
            current = current / part
            directories.append(current)
        for directory in directories:
            st = directory.lstat()
            if (
                directory.is_symlink()
                or not stat.S_ISDIR(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_mode & 0o022
            ):
                return ""
        return str(candidate)
    except (OSError, ValueError):
        return ""


def _private_native_command(kind):
    native_tools = BASE / ".build/native-tools"
    fixed = {
        "kiro": native_tools / "bin/kiro-cli",
        "devin": native_tools / "bin/devin",
        # Resolve to the verified package entry file. The bin alias inside
        # npm's .bin directory is a symlink and is not an execution target.
        "minimax": native_tools / "minimax/node_modules/@minimax-ai/code/cli.js",
        "auggie": native_tools / "auggie/node_modules/@augmentcode/auggie/auggie-v2.mjs",
    }.get(kind)
    if fixed is None:
        return ""
    return _trusted_executable(fixed, root=native_tools)


def _junie_installed_binary():
    """Select only the user's current, already-installed Junie version."""
    data = Path.home() / ".local/share/junie"
    versions = data / "versions"
    current = data / "current"
    try:
        if not _trusted_user_directory(versions):
            return ""
        st = current.lstat()
        if not current.is_symlink() or st.st_uid != os.getuid():
            return ""
        target_text = os.readlink(current)
        target = Path(target_text)
        if not target.is_absolute():
            target = current.parent / target
        target = Path(os.path.abspath(target))
        versions = Path(os.path.abspath(versions))
        if target.parent != versions or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", target.name):
            return ""
        return _trusted_executable(target / "junie", root=versions)
    except (OSError, ValueError):
        return ""


def resolve_command(kind, entry):
    spec = ADAPTERS[kind]
    if kind == "echo":
        return ""
    if spec.bundled:
        arch = "arm64" if platform.machine() == "arm64" else "x64"
        target = BASE / "sdk/node_modules" / spec.bundled.format(arch=arch)
        if kind in {"qoder", "codebuddy"}:
            return str(target) if target.is_file() else ""
        if kind == "copilot":
            # The Node bridge imports the pinned SDK and uses its stdio runtime.
            return (
                str(target)
                if (
                    target.is_file()
                    and os.access(target, os.X_OK)
                    and (BASE / "sdk/copilot.mjs").is_file()
                    and binary_path("node")
                )
                else ""
            )
        if "command" not in entry and target.is_file() and os.access(target, os.X_OK):
            return str(target)
    if kind == "grok" and "command" not in entry:
        stable = Path.home() / ".local/bin/grok"
        if stable.is_file() and os.access(stable, os.X_OK):
            return str(stable)
    if "command" in entry:
        return binary_path(os.path.expanduser(entry["command"]))
    if kind == "junie":
        # The PATH entry on common installs is an updater shim that requires
        # the user's shared data tree. Use only its validated current binary;
        # absent that, require an explicit configured command.
        return _junie_installed_binary()
    resolved = binary_path(spec.command)
    if resolved:
        return resolved
    if kind == "zcode":
        app_command = Path("/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs")
        resolved = _trusted_executable(app_command, root=Path("/Applications/ZCode.app"))
        if resolved:
            return resolved
    return _private_native_command(kind)


@dataclass(frozen=True)
class Profile:
    key: str
    kind: str
    label: str
    command: str
    root: Path
    models: tuple[str, ...]
    options: dict
    discovered: tuple[Model, ...] = ()
    preferred: str | None = None
    discover_models: bool = False
    mobile_approval: str | None = None
    environment: execution_environment.Environment = execution_environment.Environment()

    def __post_init__(self):
        mobile_approval.validate_host(self.kind, self.mobile_approval)

    @cached_property
    def catalog(self):
        return build_catalog(self)

    def choice(self, value=None):
        return select(self, value)

    @property
    def luna_responses(self):
        return (
            self.kind == "freehand"
            and self.models == (LUNA_ROUTE,)
            and self.options.get("provider") == "openai-responses"
            and self.options.get("api_base") == MODEL_BASE
            and "api_key_env" not in self.options
        )

    @property
    def model_provider(self):
        return LUNA_PROVIDER if self.luna_responses else self.kind

    @property
    def default(self):
        return self.choice().id

    def model(self, value):
        return self.choice(value).id

    def route(self, meta):
        return self.choice(meta["model"]).route(meta.get("_effort"))

    def context(self, thread, state, native_id):
        cwd = allowed(self.root, thread["cwd"])
        if str(cwd) != thread["cwd"]:
            raise ValueError("Workspace moved")
        if self.kind != "echo" and not self.command:
            raise RuntimeError(f"{self.label} executable unavailable")
        thread_isolated = {
            "cursor", "amp", "auggie", "codex", "dsh", "cline", "zcode",
            "minimax", "junie", "goose", "vibe", "kiro", "devin",
        }
        home = (
            mkdir(state / "home")
            if self.kind in thread_isolated
            else mkdir(HOME / "workers" / self.key)
        )
        if sys.platform == "linux" and self.kind == "freehand":
            home = mkdir(state / "home")
        tmp = mkdir(home / "tmp")
        node = binary_path("node")
        paths = [
            str(Path(node).parent) if node else "",
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
        env = {
            "HOME": str(home),
            "PATH": os.pathsep.join(x for x in paths if x),
            "TMPDIR": str(tmp) + "/",
            "LANG": "en_US.UTF-8",
            "NO_COLOR": "1",
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "NO_PROXY": "127.0.0.1,localhost,::1",
        }
        if self.kind == "junie":
            # Use a per-thread data directory and invoke the selected binary
            # directly; this avoids running the updater shim under an isolated
            # HOME and keeps Junie's writable state inside the thread sandbox.
            junie_data = mkdir(state / "junie-data")
            env["JUNIE_DATA"] = str(junie_data)
            env["JUNIE_SKIP_UPDATE_CHECK"] = "true"
            env["JUNIE_LOG_PROMPT_USAGE"] = "false"
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            value = self.options.get("_network", {}).get(key, os.environ.get(key))
            if value and re.fullmatch(
                r"(?:http|socks5)://(?:127\.0\.0\.1|localhost):\d+", value
            ):
                env[key] = value
        # An operator can supply only this backend's provider variables in a private file.
        secret = HOME / "providers" / (self.key + ".json")
        if secret.exists():
            if (
                secret.is_symlink()
                or secret.stat().st_mode & 0o077
                or secret.stat().st_uid != os.getuid()
            ):
                raise ValueError("Unsafe provider file permissions")
            for k, v in json.loads(secret.read_text()).items():
                if not re.fullmatch(
                    r"[A-Z][A-Z0-9_]*_(API_KEY|AUTH_TOKEN|BASE_URL|ACCESS_TOKEN|API_BASE|MODEL|PROJECT|PROJECT_ID)",
                    k,
                ) or not isinstance(v, str):
                    raise ValueError("Unsupported provider variable")
                env[k] = v
        grants = execution_environment.configure(self.environment, HOME, env, mkdir)
        if self.kind == "pi" and self.environment.mode == "native":
            # Preserve the profile's model routes, MCP bindings and session identity.
            env["PI_CODING_AGENT_DIR"] = str(home / ".pi/agent")
        prefix = () if self.kind == "echo" else sandbox(self, state, home, node, grants)
        model, effort = self.route(thread)
        if self.kind == "pi":
            # Keep model-specific credentials out of other providers' worker environments.
            if not model.startswith("scoheart-ai-gateway/"):
                env.pop("AGW_PI_CLOUD_API_KEY", None)
            if model != "windows/mistral-5-nano":
                env.pop("AGW_MISTRAL_API_KEY", None)
        options = dict(self.options)
        if self.kind == "freehand":
            options["_agw_host_id"] = self.key
        options.pop("_effort", None)
        if effort is not None:
            options["_effort"] = effort
        return Context(
            self.kind,
            cwd,
            state,
            self.command,
            env,
            model,
            native_id,
            options,
            prefix,
            workspace_root=self.root,
        )


def project_read_only(profile):
    """A local grant names one exact project. Never inherit it in scratch."""
    if profile.kind not in READ_ONLY_PROJECTS:
        return False
    return not (
        profile.kind == "pi" and sys.platform == "darwin"
        and getattr(profile, "options", {}).get("pi_write_root") == str(profile.root)
        and profile.root != BASE and BASE not in profile.root.parents
    )


def sandbox(profile, state, home, node, grants=((), ())):
    """Never lift isolation on launch failure."""
    if sys.platform == "linux":
        from .linux_worker import sandbox as linux_sandbox

        return linux_sandbox(profile, state)
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists():
        raise RuntimeError("macOS execution isolation is unavailable")
    executable = Path(profile.command).resolve()
    code = {BASE / "agw", BASE / "sdk", Path(profile.command), executable}
    if profile.kind == "cursor":
        versions = Path.home() / ".local/share/cursor-agent/versions"
        if _trusted_user_directory(versions) and executable.parent.parent == versions:
            if _trusted_executable(executable, root=versions):
                code.add(executable.parent)
    elif profile.kind == "junie":
        versions = Path.home() / ".local/share/junie/versions"
        if _trusted_user_directory(versions) and executable.parent.parent == versions:
            if _trusted_executable(executable, root=versions):
                code.add(executable.parent)
    elif profile.kind == "vibe":
        runtime = Path.home() / ".local/share/uv/tools/mistral-vibe"
        if _trusted_user_directory(runtime) and executable.is_relative_to(runtime):
            if _trusted_executable(executable, root=runtime):
                code.add(runtime)
    if node:
        code.add(Path(node).resolve().parent.parent)
    for p in (executable, Path(node).resolve() if node else executable):
        for parent in p.parents:
            if parent.name in {"node_modules", "freehand-ai"}:
                code.add(parent)
    if profile.kind == "freehand":
        runtime = executable.parent / "python"
        if runtime.exists():
            code.add(runtime.resolve().parent.parent)
    q = lambda p: json.dumps(str(p), ensure_ascii=False)
    reads = [
        "/System",
        "/usr",
        "/Library/Frameworks",
        "/Library/Apple",
        "/Library/Preferences",
        "/bin",
        "/sbin",
        "/dev",
        "/private/etc",
        "/private/var/db/timezone",
        "/private/var/run",
        "/opt/homebrew",
        "/etc",
        "/var/run",
        profile.root,
        home,
        state,
        *code,
        *grants[0],
    ]
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        "(deny file-read-data file-map-executable (subpath "
        + q(Path.home())
        + ") (subpath "
        + q(HOME)
        + ') (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/folders"))',
        "(deny appleevent-send mach-priv-host-port process-info* signal)",
        "(allow process-info* signal (target self))",
        "(deny network-inbound network-bind)",
        '(allow network-inbound network-bind (local ip "localhost:*"))',
        "(allow file-read-data file-map-executable "
        + " ".join("(subpath " + q(p) + ")" for p in reads)
        + ")",
        "(allow file-write* (subpath "
        + q(profile.root)
        + ") (subpath "
        + q(home)
        + ") (subpath "
        + q(state)
        + ') (literal "/dev/null") (literal "/dev/tty"))',
        "(deny file-read-data file-write* file-map-executable (subpath "
        + q(HOME / "providers")
        + ") (subpath "
        + q(HOME / "hosts")
        + ") (subpath "
        + q(HOME / "sessions")
        + "))",
    ]
    for path in grants[1]:
        rules.append("(allow file-write* (subpath " + q(path) + "))")
    deny_parts = "|".join(sorted(re.escape(p) for p in PROTECTED))
    rules.append(
        "(deny network-outbound (remote unix-socket (subpath " + q(HOME) + ")))"
    )
    # Anchor exclusions in the project so synthetic per-provider home directories can work.
    patt = (
        "^"
        + re.escape(str(profile.root))
        + "/(.*/)?("
        + deny_parts
        + r"|\.env(\.[^/]*)?|[^/]+\.(pem|key|p12|pfx)|auth\.json|credentials\.json)(/|$)"
    )
    rules.append(
        '(deny file-read-data file-write* file-map-executable (regex #"'
        + patt.replace('"', r"\"")
        + '"))'
    )
    if profile.kind == "zcode":
        env_parent_pattern = "^(" + "|".join(
            re.escape(str(parent)) for parent in profile.root.parents if parent != Path("/")
        ) + r")/\.env(\.[^/]*)?$"
        env_project_pattern = (
            "^" + re.escape(str(profile.root)) + r"/(.*/)?\.env(\.[^/]*)?$"
        )
        rules.append(
            '(deny file-read-metadata (regex #"'
            + env_project_pattern.replace('"', r'\"')
            + '"))'
        )
        rules.append(
            '(deny file-read-data file-read-metadata (regex #"'
            + env_parent_pattern.replace('"', r"\"")
            + '"))'
        )
    if project_read_only(profile):
        rules.append("(deny file-write* (subpath " + q(profile.root) + "))")
    elif profile.kind == "pi":
        # Keep repository-local executable configuration and hooks immutable.
        protected = "^" + re.escape(str(profile.root)) + r"/(.*/)?(\.pi|\.githooks|id_rsa|id_ed25519)(/|$)"
        rules.append('(deny file-write* (regex #"' + protected.replace('"', r'\"') + '"))')
    if profile.root in BASE.parents:
        rules.append("(deny file-write* (subpath " + q(BASE) + "))")
    return ("/usr/bin/sandbox-exec", "-p", "\n".join(rules))


class Config:
    def __init__(self, path=None):
        self.path = path or HOME / "config.toml"
        data = tomllib.loads(self.path.read_text())
        self.profiles = {}
        self.idle = max(10, min(86400, int(data.get("idle_seconds", 600))))
        self.approval = max(5, min(110, int(data.get("approval_seconds", 90))))
        self.worker_silence = max(
            30, min(86400, int(data.get("worker_silence_seconds", 600)))
        )
        self.limit = max(1, min(16, int(data.get("max_active", DEFAULT_MAX_ACTIVE))))
        self.global_limit = max(
            1, int(data.get("max_active_global", DEFAULT_MAX_ACTIVE_GLOBAL))
        )
        self.network = data.get("network", {})
        for name, entry in data["agents"].items():
            kind = entry.get("backend", name)
            if not re.fullmatch("[a-z][a-z0-9_-]{0,39}", name) or kind not in ADAPTERS:
                raise ValueError("Invalid agent entry")
            root = (
                Path(entry.get("root", data["root"])).expanduser().resolve(strict=True)
            )
            if (
                not root.is_dir()
                or root in (Path.home(), Path("/"))
                or root == HOME
                or root in HOME.parents
                or HOME in root.parents
                or any(
                    p.casefold() in PROTECTED
                    for p in (
                        root.parts[2:]
                        if root.parts[:2] == ("/", "private")
                        else root.parts
                    )
                )
            ):
                raise ValueError("Choose a dedicated workspace")
            discover_models = entry.get("discover_models", True)
            if not isinstance(discover_models, bool) or not isinstance(
                entry.get("models", []), list
            ):
                raise ValueError("Invalid model configuration")
            models = tuple(entry.get("models") or [""])
            if any(
                not isinstance(x, str) or x.startswith("-") or len(x) > 250
                for x in models
            ):
                raise ValueError("Invalid model key")
            # These CLIs select a model solely from their own isolated native
            # profile and expose no model flag. Do not publish a Gateway model
            # choice that the worker would have to ignore.
            if kind in {"zcode", "vibe"} and any(models):
                raise ValueError("This backend only supports its native default model")
            options = entry.get("options", {})
            if not isinstance(options, dict):
                raise ValueError("Invalid agent options")
            if "pi_write_root" in options and (
                kind != "pi" or sys.platform != "darwin" or options["pi_write_root"] != str(root)
                or root == BASE or BASE in root.parents
            ):
                raise ValueError("Pi write access requires its exact local macOS project root")
            if kind in {"zcode", "vibe"} and options.get("model"):
                raise ValueError("This backend only supports its native default model")
            self.profiles[name] = Profile(
                name,
                kind,
                entry.get("name", "Mac · " + ADAPTERS[kind].label),
                resolve_command(kind, entry),
                root,
                models,
                dict(options, _network=self.network),
                discover_models=discover_models,
                mobile_approval=entry.get("mobile_approval"),
            )
            # Reject malformed local catalogs before publishing any choices.
            self.profiles[name].choice()
        self.enabled = set(data.get("enabled", []))
        saved = self.path.with_name("enabled.json")
        if saved.exists():
            self.enabled = set(json.loads(saved.read_text()))
        if not self.enabled.issubset(self.profiles):
            raise ValueError("Unknown enabled backend")

    def save_enabled(self):
        path = self.path.with_name("enabled.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self.enabled)))
        tmp.replace(path)
