"""Local management commands. Secret pairing payloads require an interactive tty."""

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import fcntl
import json
import os
import plistlib
import re
import getpass
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from .config import BASE, HOME, BINARY, SOCKET, Config, init, mkdir, binary_path
from .engine import Host
from .service import Service, command
from .store import dump
from .health import Health
from .pairing import pairing_qr
from .doctor import inspect_profiles
from .gateway_contracts import validate_pi_models, validate_grok_config

LABEL = "dev.scoheart.agent-gateway"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
DOMAIN = f"gui/{os.getuid()}"


def launchctl(*args, check=True):
    return subprocess.run(
        ["/bin/launchctl", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=check,
    ).returncode


def installed():
    return launchctl("print", DOMAIN + "/" + LABEL, check=False) == 0


def unload():
    # launchctl bootout returns before the old service relinquishes its label.
    launchctl("bootout", DOMAIN + "/" + LABEL)
    until = time.monotonic() + 32
    while installed():
        if time.monotonic() >= until:
            raise RuntimeError("Previous LaunchAgent did not stop")
        time.sleep(0.2)


def load():
    for delay in (0, 0.3, 0.6, 1, 2):
        time.sleep(delay)
        if launchctl("bootstrap", DOMAIN, str(PLIST), check=False) == 0 or installed():
            return
    raise RuntimeError("Could not start the LaunchAgent")


def install_command():
    link = Path.home() / ".local/bin/agrctl"
    if (
        link.is_symlink()
        and link.resolve() != (BASE / "agrctl").resolve()
        or link.exists()
        and not link.is_symlink()
    ):
        raise RuntimeError("An unrelated executable already uses the name agrctl")
    link.parent.mkdir(exist_ok=True, parents=True)
    if not link.exists():
        link.symlink_to(BASE / "agrctl")
    old = link.with_name("agw")
    if old.is_symlink() and old.readlink() == BASE / "agwctl":
        old.unlink()


def install():
    if sys.platform != "darwin" or "AGW_HOME" in os.environ:
        raise RuntimeError("LaunchAgent requires macOS and the standard AGW_HOME")
    if not BINARY.is_file():
        raise RuntimeError("Build the transport before installation")
    init()
    Config()
    if (
        PLIST.is_symlink()
        or PLIST.exists()
        and plistlib.loads(PLIST.read_bytes()).get("WorkingDirectory") != str(BASE)
    ):
        raise RuntimeError("An unrelated LaunchAgent already uses this label")
    install_command()
    PLIST.parent.mkdir(exist_ok=True, parents=True)
    # Avoid shell-specific temporary symlinks and credentials in the LaunchAgent.
    bins = [
        str(Path(binary_path(x)).parent)
        for x in ("node", "pi", "opencode", "agy", "grok", "qwen", "kilo")
        if binary_path(x)
    ]
    paths = [
        *bins,
        str(Path.home() / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    plist = {
        "Label": LABEL,
        "ProgramArguments": [str(BASE / "agrctl"), "serve"],
        "WorkingDirectory": str(BASE),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ExitTimeOut": 25,
        "Umask": 0o077,
        "EnvironmentVariables": {
            "PATH": os.pathsep.join(dict.fromkeys(paths)),
            "LANG": "en_US.UTF-8",
        },
    }
    PLIST.write_bytes(plistlib.dumps(plist))
    PLIST.chmod(0o600)
    if installed():
        unload()
    load()


def upgrade_scheduling(plist=PLIST, base=BASE):
    """Remove only this checkout's legacy background policy, without loading it."""
    parent = plist.parent.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.getuid()
        or parent.st_mode & 0o022
    ):
        raise RuntimeError("Unsafe LaunchAgent directory")

    def signature(st):
        return (
            st.st_dev,
            st.st_ino,
            st.st_uid,
            st.st_mode,
            st.st_nlink,
            st.st_size,
            st.st_mtime_ns,
            st.st_ctime_ns,
        )

    fd = os.open(plist, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    temporary = None
    try:
        with os.fdopen(fd, "rb") as source:
            st = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_nlink != 1
                or st.st_mode & 0o7022
                or st.st_size > 1_000_000
            ):
                raise RuntimeError("Unsafe LaunchAgent file")
            fcntl.flock(source.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            raw = source.read(1_000_001)
            if len(raw) > 1_000_000:
                raise RuntimeError("Unsafe LaunchAgent file")
            try:
                data = plistlib.loads(raw)
            except Exception:
                raise RuntimeError("Invalid LaunchAgent plist") from None
            if (
                not isinstance(data, dict)
                or data.get("Label") != LABEL
                or data.get("WorkingDirectory") != str(base)
                or data.get("ProgramArguments") != [str(base / "agrctl"), "serve"]
                or "Program" in data
            ):
                raise RuntimeError("Unrelated LaunchAgent")
            if "ProcessType" not in data:
                return False
            if data["ProcessType"] != "Background":
                raise RuntimeError("Custom LaunchAgent scheduling policy")
            del data["ProcessType"]
            fmt = (
                plistlib.FMT_BINARY if raw.startswith(b"bplist00") else plistlib.FMT_XML
            )
            output = plistlib.dumps(data, fmt=fmt, sort_keys=False)
            tmpfd, temporary = tempfile.mkstemp(
                prefix="." + plist.name + "-", dir=plist.parent
            )
            with os.fdopen(tmpfd, "wb") as out:
                out.write(output)
                out.flush()
                os.fchmod(out.fileno(), stat.S_IMODE(st.st_mode))
                os.fsync(out.fileno())
            # Refuse to replace a file changed since the initial read.
            if (
                signature(os.fstat(source.fileno())) != signature(st)
                or signature(plist.lstat()) != signature(st)
                or signature(plist.parent.lstat())[:4] != signature(parent)[:4]
            ):
                raise RuntimeError("LaunchAgent changed during migration")
            os.replace(temporary, plist)
            temporary = None
            with contextlib.suppress(OSError):
                dirfd = os.open(plist.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(dirfd)
                finally:
                    os.close(dirfd)
            return True
    finally:
        if temporary is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)


async def readiness():
    for _ in range(80):
        try:
            value = await command("status")
            if value["transport"]:
                return value
        except (OSError, ValueError):
            pass
        await asyncio.sleep(0.2)
    raise RuntimeError("Daemon did not become ready")


async def stdio(cfg, key):
    """Local client testing. Uses a different thread index from the remote service."""
    host = Host(cfg, cfg.profiles[key], "local", {"status": "disabled"})

    async def write(msg):
        sys.stdout.write(dump(msg) + "\n")
        sys.stdout.flush()

    from . import host_ops

    pending = set()
    semaphores = {"long": asyncio.Semaphore(4), "control": asyncio.Semaphore(8)}

    async def run_parallel(message, kind):
        async with semaphores[kind]:
            await host.handle(write, message)

    try:
        while raw := await asyncio.to_thread(sys.stdin.buffer.readline):
            try:
                msg = json.loads(raw)
            except ValueError:
                await write(
                    {"id": None, "error": {"code": -32700, "message": "Invalid JSON"}}
                )
                continue
            method = msg.get("method") if isinstance(msg, dict) else None
            params = msg.get("params") if isinstance(msg, dict) else None
            kind = host_ops.parallel_class(method, params or {})
            if (
                isinstance(method, str)
                and kind is None
                and method
                in {
                    "thread/search",
                    "thread/search/stream",
                }
            ):
                kind = "long"
            elif (
                isinstance(method, str)
                and kind is None
                and method
                in {
                    "thread/search/cancel",
                    "thread/search/stream/cancel",
                }
            ):
                kind = "control"
            if kind:
                if len(pending) >= 24:
                    await asyncio.wait(
                        tuple(pending), return_when=asyncio.FIRST_COMPLETED
                    )
                task = asyncio.create_task(run_parallel(msg, kind))
                pending.add(task)

                def done(completed):
                    pending.discard(completed)
                    if not completed.cancelled():
                        with contextlib.suppress(Exception):
                            completed.exception()

                task.add_done_callback(done)
            else:
                await host.handle(write, msg)
    finally:
        for task in tuple(pending):
            task.cancel()
        if pending:
            await asyncio.gather(*tuple(pending), return_exceptions=True)
        await host.close()
        from .session_archive import drain

        await drain()


async def cli(args):
    action = args.command
    if action == "archive":
        import sqlite3
        from .session_archive import SessionArchive, select_account

        try:
            account = select_account(HOME, args.account)
            archive = SessionArchive(HOME, account)
            if args.action == "enable":
                archive.enable()
            elif args.action == "disable":
                archive.disable()
            print(json.dumps(archive.status(), ensure_ascii=False))
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(
                "agrctl archive: "
                + (
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "Local archive unavailable"
                ),
                file=sys.stderr,
            )
            raise SystemExit(1) from None
        return
    if action == "runtime":
        from .runtime import Binding, profile_available

        if args.action == "history":
            from .runtime_history import RuntimeHistory

            binding = Binding(HOME / "runtime-binding.json").load()
            history = RuntimeHistory(
                HOME,
                binding,
                agent_ids=args.agent,
                configured_agents=set(Config().profiles),
            )
            if args.upload:
                status = await command("runtime-status")
                if (
                    not isinstance(status, dict)
                    or status.get("bound") is not True
                    or status.get("connected") is not True
                    or status.get("deviceId") != (binding or {}).get("deviceId")
                    or status.get("hostAccountValidated") is not True
                    or status.get("cloudOnlyErrors") != {}
                ):
                    raise RuntimeError(
                        "Runtime must be connected with its local Host account validated"
                    )
                result = await history.upload(consent=True)
            else:
                result = history.dry_run()
            print(json.dumps(result, ensure_ascii=False))
            return
        if args.action == "bind":
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise RuntimeError("Runtime binding requires a local terminal")
            cfg = Config()
            allowed = sorted(set(args.allow_agent))
            cloud_only = sorted(set(args.cloud_only_agent))
            if not allowed or not set(cloud_only).issubset(allowed):
                raise ValueError("Select an explicit local runtime agent allowlist")
            for key in allowed:
                profile = cfg.profiles.get(key)
                if profile is None:
                    raise ValueError("Unknown runtime profile")
                if key in cloud_only:
                    if (
                        key in cfg.enabled
                        or profile.kind == "echo"
                        or not profile_available(profile)
                    ):
                        raise ValueError("Cloud-only profile is not locally available")
                elif key not in cfg.enabled:
                    raise ValueError("Select locally enabled Agent Gateway profiles")
            allowed_models = {}
            for item in args.allow_model:
                if "=" not in item:
                    raise ValueError("Use --allow-model profile=model")
                key, model = item.split("=", 1)
                if key not in allowed or model not in cfg.profiles[key].catalog:
                    raise ValueError("Model is outside the selected local profile")
                allowed_models.setdefault(key, []).append(model)
            token = getpass.getpass("Agent Gateway cloud device token (input hidden): ")
            if not token:
                raise ValueError("Empty device token")
            value = {
                "endpoint": args.endpoint,
                "deviceId": args.device_id,
                "token": token,
                "accountScope": __import__("uuid").uuid4().hex,
                "allowedAgents": allowed,
                "cloudOnlyAgents": cloud_only,
                "allowedModels": allowed_models,
                "shareContent": args.share_content,
                "enabled": False,
            }
            await command("runtime-bind", binding=value)
            print("Device bound locally. Run agrctl runtime connect to enable cloud sync.")
            return
        value = await command("runtime-" + args.action)
        if args.action == "unbind":
            print("Local device token removed. Revoke the device separately in the cloud UI.")
            return
        if args.json:
            print(json.dumps(value, ensure_ascii=False))
        else:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        return
    if action == "upgrade-scheduling":
        if sys.platform != "darwin" or "AGW_HOME" in os.environ:
            raise RuntimeError("LaunchAgent requires macOS and the standard AGW_HOME")
        changed = upgrade_scheduling()
        if args.json:
            print(json.dumps({"changed": changed, "restartRequired": changed}))
        else:
            print(
                "Scheduling policy updated. Run agrctl restart when idle to apply it."
                if changed
                else "LaunchAgent already uses the default scheduling policy."
            )
        return
    if action == "init":
        print(init())
        return
    if action == "install":
        install()
        await readiness()
        print("Agent Gateway is running and will start at login.")
        return
    if action in {"stop", "restart", "start", "uninstall"}:
        if (
            "AGW_HOME" in os.environ
            or not PLIST.exists()
            or PLIST.is_symlink()
            or plistlib.loads(PLIST.read_bytes()).get("WorkingDirectory") != str(BASE)
        ):
            raise RuntimeError("No matching LaunchAgent. Run agrctl install first.")
        if action in {"restart", "stop", "uninstall"} and installed():
            unload()
        if action in {"start", "restart"}:
            if not installed():
                load()
            await readiness()
        if action == "uninstall":
            PLIST.unlink()
            link = Path.home() / ".local/bin/agrctl"
            if link.is_symlink() and link.resolve() == (BASE / "agrctl").resolve():
                link.unlink()
        print(action + " OK")
        return
    if action == "serve":
        await Service(Config()).serve()
        return
    if action == "health":
        value = Health(HOME).report()
    elif action == "provider":
        cfg = Config()
        if args.agent not in cfg.profiles or cfg.profiles[args.agent].kind == "echo":
            raise ValueError("Select a native agent")
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise RuntimeError("Provider setup requires a local terminal")
        if not re.fullmatch(
            r"[A-Z][A-Z0-9_]*_(API_KEY|AUTH_TOKEN|BASE_URL|ACCESS_TOKEN|API_BASE|MODEL|PROJECT|PROJECT_ID)",
            args.variable,
        ):
            raise ValueError("Unsupported provider variable")
        directory = mkdir(HOME / "providers")
        path = directory / (args.agent + ".json")
        if path.is_symlink():
            raise ValueError("Invalid provider path")
        data = json.loads(path.read_text()) if path.is_file() else {}
        value = getpass.getpass(f"{args.variable} (input hidden): ")
        if not value:
            raise ValueError("Empty value")
        data[args.variable] = value
        tmp = directory / ("." + os.urandom(8).hex())
        with tmp.open("x") as out:
            out.write(dump(data))
        tmp.replace(path)
        print("Saved locally with mode 0600. Start a new thread to use this provider.")
        return
    elif action == "doctor":
        cfg = Config()
        value = dict(
            transport=BINARY.is_file(),
            macos_sandbox=Path("/usr/bin/sandbox-exec").exists(),
            node=bool(binary_path("node")),
            sdk=all(
                (BASE / "sdk/node_modules" / pkg / "package.json").is_file()
                for pkg in (
                    "@tencent-ai/agent-sdk",
                    "@qoder-ai/qoder-agent-sdk",
                    "@anthropic-ai/claude-agent-sdk",
                    "@github/copilot-sdk",
                    "@factory/cli",
                )
            ),
            nativeProfiles=inspect_profiles(cfg.profiles, cfg.enabled),
            agents={
                k: bool(p.command or p.kind == "echo") for k, p in cfg.profiles.items()
            },
            socket=SOCKET.is_socket(),
        )
        if args.pi_models:
            try:
                value["piModels"] = validate_pi_models(
                    json.loads(Path(args.pi_models).read_text())
                )
            except (OSError, ValueError, TypeError):
                value["piModels"] = [{"status": "unverified", "reason": "read"}]
        if args.grok_config:
            import tomllib

            try:
                value["grokConfig"] = validate_grok_config(
                    tomllib.loads(Path(args.grok_config).read_text())
                )
            except (OSError, ValueError, TypeError):
                value["grokConfig"] = [{"status": "unverified", "reason": "read"}]
        if sys.platform == "linux":
            value.pop("macos_sandbox")
            value["bubblewrap"] = Path("/usr/bin/bwrap").is_file()
            value["socat"] = Path("/usr/bin/socat").is_file()
    elif action == "stdio":
        await stdio(Config(), args.agent)
        return
    elif action == "agents" and args.action != "list":
        value = await command(args.action, host=args.agent)
    elif action in {"agents", "status"}:
        value = await command("status")
    elif action == "logs":
        filters = {
            key: value
            for key, value in (
                ("limit", args.limit),
                ("trace", args.trace),
                ("flow", args.flow),
                ("selectionRef", args.selection),
                ("since", args.since),
                ("before", args.before),
            )
            if value is not None
        }
        try:
            value = await command(action, host=args.agent, **filters)
        except Exception:
            raise RuntimeError("Could not query logs") from None
    elif action == "sessions":
        value = await command(action, host=args.agent)
    elif action == "clients":
        value = await command("clients", host=args.agent, detail=args.detail)
    elif action == "models":
        value = await command("models", host=args.agent, refresh=args.refresh)
    elif action == "revoke":
        value = await command("revoke", host=args.agent, clientId=args.client_id)
    elif action == "pair":
        if not sys.stdout.isatty():
            raise RuntimeError("Pairing is shown only in a local terminal")
        pair = await command("pair", host=args.agent)
        qr = pairing_qr(pair)
        print("Pair this host only in the ChatGPT mobile app:", args.agent)
        qr.print_ascii(tty=True)
        if pair.get("manualPairingCode"):
            print("Manual code:", pair["manualPairingCode"])
        print("Expires:", pair["expiresAt"])
        return
    else:
        raise ValueError("Invalid action")
    if action in ("agents", "status") and "agents" in value and not args.json:
        if action == "status" and (limits := value.get("concurrency")):
            print(
                f"Active turns {limits['active']}/{limits['maxActiveGlobal']} "
                f"global, {limits['maxActivePerHost']} per host"
            )
        for item in value["agents"]:
            print(
                f"{item['id']:<14} {item['status']:<12} {item['active']} running   {item['name']}"
            )
    else:
        print(json.dumps(value, ensure_ascii=False, indent=None if args.json else 2))


def log_limit(value):
    if not re.fullmatch(r"[0-9]{1,4}", value) or not 1 <= int(value) <= 2000:
        raise argparse.ArgumentTypeError("expected a limit from 1 to 2000")
    return int(value)


def log_reference(value):
    if not re.fullmatch(r"[0-9a-f]{16}", value):
        raise argparse.ArgumentTypeError("expected 16 lowercase hexadecimal characters")
    return value


def log_time(value):
    try:
        if re.fullmatch(r"-?[0-9]{1,19}", value):
            millis = int(value)
        else:
            if len(value) > 64 or not re.search(r"[Tt ]", value):
                raise ValueError()
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError()
            delta = parsed.astimezone(timezone.utc) - datetime(
                1970, 1, 1, tzinfo=timezone.utc
            )
            millis = (
                delta.days * 86400 + delta.seconds
            ) * 1000 + delta.microseconds // 1000
        if not -(2**63) <= millis < 2**63:
            raise ValueError()
        return millis
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(
            "expected Unix milliseconds or a timezone-aware ISO timestamp"
        ) from None


def add_history_arguments(parser):
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--upload", action="store_true")
    parser.add_argument("--agent", action="append")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        prog="agrctl", description="Native CLI remote control gateway"
    )
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "init",
        "install",
        "upgrade-scheduling",
        "uninstall",
        "start",
        "stop",
        "restart",
        "status",
        "health",
        "serve",
    ):
        sub.add_parser(name)
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--pi-models", metavar="PATH")
    doctor.add_argument("--grok-config", metavar="PATH")
    provider = sub.add_parser("provider")
    provider.add_argument("agent")
    provider.add_argument("variable")
    a = sub.add_parser("agents").add_subparsers(dest="action", required=True)
    archive = sub.add_parser("archive")
    archive.add_argument("action", choices=("enable", "disable", "status"))
    archive.add_argument("--account")
    runtime = sub.add_parser("runtime").add_subparsers(dest="action", required=True)
    bind = runtime.add_parser("bind")
    bind.add_argument("--endpoint", required=True)
    bind.add_argument("--device-id", required=True)
    bind.add_argument("--allow-agent", action="append", default=[])
    bind.add_argument("--cloud-only-agent", action="append", default=[])
    bind.add_argument("--allow-model", action="append", default=[])
    bind.add_argument("--share-content", action="store_true")
    history = runtime.add_parser("history")
    add_history_arguments(history)
    for name in ("status", "connect", "disconnect", "unbind"):
        runtime.add_parser(name)
    a.add_parser("list")
    for name in ("enable", "disable", "sync-version"):
        a.add_parser(name).add_argument("agent")
    for name in ("pair", "stdio", "clients", "revoke", "models"):
        cmd = sub.add_parser(name)
        cmd.add_argument("agent")
        if name == "clients":
            cmd.add_argument("--detail", action="store_true")
        if name == "models":
            cmd.add_argument("--refresh", action="store_true")
        if name == "revoke":
            cmd.add_argument("client_id")
    for name in ("sessions", "logs"):
        cmd = sub.add_parser(name)
        if name == "sessions":
            cmd.add_argument("action", choices=["list"], nargs="?")
        cmd.add_argument("--agent")
        if name == "logs":
            cmd.add_argument(
                "--limit", type=log_limit, help="maximum rows (default 300)"
            )
            cmd.add_argument("--trace", type=log_reference)
            cmd.add_argument("--flow", type=log_reference)
            cmd.add_argument("--selection", type=log_reference)
            cmd.add_argument("--since", type=log_time)
            cmd.add_argument("--before", type=log_time)

            def logs_error(_message):
                cmd.exit(2, "agrctl logs: invalid arguments\n")

            cmd.error = logs_error
            # Unknown options are reported by the root parser after the
            # subparser returns. Do not echo them for the logs command.
            if sys.argv[1:2] == ["logs"] or (
                len(sys.argv) > 2
                and sys.argv[1].startswith("-")
                and sys.argv[2] == "logs"
            ):
                parser.error = logs_error
    try:
        asyncio.run(cli(parser.parse_args()))
    except KeyboardInterrupt:
        pass
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        subprocess.CalledProcessError,
    ) as exc:
        print(
            "agrctl:",
            str(exc)
            if isinstance(exc, (RuntimeError, ValueError))
            else type(exc).__name__,
            file=sys.stderr,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
