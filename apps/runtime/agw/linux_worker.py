"""Run a local-model Freehand worker in private Linux namespaces (WSL2)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

BWRAP = "/usr/bin/bwrap"
SOCAT = "/usr/bin/socat"
SOCKET = "/run/model.sock"


def local_port(options):
    url = urlsplit(options.get("api_base", ""))
    if (
        options.get("provider") != "openai-chat"
        or url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or "arca_profile_id" in options
    ):
        raise ValueError("Linux Freehand requires a local OpenAI Chat endpoint")
    return url.port


def omni_binding():
    """Only the local stdio broker socket may cross into this worker."""
    directory = Path.home() / ".local/state/freehand-omni"
    path = directory / "omni.sock"
    for target, check in ((directory, stat.S_ISDIR), (path, stat.S_ISSOCK)):
        st = target.lstat()
        if (
            not check(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
            or target.resolve() != target
        ):
            raise ValueError("Unsafe Omni broker")
    return ["--ro-bind", str(path), "/run/omni.sock"]


def sandbox(profile, state):
    from .workspace import check_relative

    if profile.kind != "freehand" or not all(
        os.access(p, os.X_OK) for p in (BWRAP, SOCAT)
    ):
        raise RuntimeError("Linux requires Freehand, bubblewrap and socat")
    local_port(profile.options)
    runtime = Path(profile.command).resolve().parent.parent
    if not (runtime / "pyvenv.cfg").is_file() or not (
        runtime / "bin/python"
    ).resolve().is_relative_to("/usr/bin"):
        raise RuntimeError("Use the Freehand venv installed with the system Python")
    code = Path(__file__).resolve().parent
    root = profile.root
    if (
        not root.is_relative_to(Path.home()) and not root.is_relative_to("/tmp")
    ) or any(
        p.is_relative_to(root) or root.is_relative_to(p) for p in (code, runtime, state)
    ):
        raise ValueError("Use a dedicated Linux workspace")

    # Never mount a project containing credentials or special files. The
    # configured workspace is dedicated to this agent, not a shared checkout.
    def fail_walk(exc):
        raise ValueError("Cannot inspect Linux workspace") from exc

    for _, dirs, files, fd in os.fwalk(root, onerror=fail_walk):
        for name in dirs + files:
            check_relative(Path(name))
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not (
                stat.S_ISDIR(st.st_mode)
                or stat.S_ISREG(st.st_mode)
                and st.st_nlink == 1
            ):
                raise ValueError("Unsafe file in Linux workspace")
    args = [
        BWRAP,
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/run",
    ]
    for name in ("bin", "lib", "lib64", "sbin"):
        path = "/usr/" + name
        if Path(path).is_dir():
            args.extend(
                ["--ro-bind", path, path, "--symlink", "usr/" + name, "/" + name]
            )
    for path in (
        "/etc/ld.so.cache",
        "/etc/ssl/certs",
        "/usr/share/zoneinfo",
        code,
        runtime,
    ):
        args.extend(["--ro-bind", str(path), str(path)])
    # HOME is per thread. Never expose siblings, provider files or the gateway socket.
    for path in (root, state):
        args.extend(["--bind", str(path), str(path)])
    return tuple(args)


class ModelBridge:
    """One Unix socket per worker. The destination comes only from local TOML."""

    def __init__(self):
        self.proc = self.tmp = None

    async def start(self, port):
        self.tmp = tempfile.TemporaryDirectory(prefix="agw-", dir="/tmp")
        path = Path(self.tmp.name) / "model.sock"
        self.proc = await asyncio.create_subprocess_exec(
            SOCAT,
            f"UNIX-LISTEN:{path},fork,mode=0600",
            f"TCP4:127.0.0.1:{port}",
            start_new_session=True,
            env={},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        async with asyncio.timeout(5):
            while not path.is_socket():
                if self.proc.returncode is not None:
                    raise RuntimeError("Failed to start local model bridge")
                await asyncio.sleep(0.01)
        return [
            "--ro-bind",
            str(path),
            SOCKET,
            "--remount-ro",
            "/",
            "--",
            "/usr/bin/python3",
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            str(port),
        ]

    async def close(self):
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            await self.proc.wait()
        if self.tmp:
            self.tmp.cleanup()
        self.proc = self.tmp = None


if __name__ == "__main__":
    # Inside the private network namespace, keep the SDK's original HTTP URL.
    import socket

    port = int(sys.argv[1])
    listener = subprocess.Popen(
        [
            SOCAT,
            f"TCP4-LISTEN:{port},bind=127.0.0.1,fork,reuseaddr",
            f"UNIX-CONNECT:{SOCKET}",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    for attempt in range(500):
        if listener.poll() is not None:
            raise SystemExit("Cannot establish model bridge")
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.01)
    else:
        raise SystemExit("Model bridge timeout")
    os.execv(sys.argv[2], sys.argv[2:])
