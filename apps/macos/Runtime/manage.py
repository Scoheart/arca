"""Apply the authenticated Desktop payload to this user only."""
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

LABEL = "dev.scoheart.agent-gateway"
DOMAIN = f"gui/{os.getuid()}/{LABEL}"


class Busy(RuntimeError):
    pass


def run(*args):
    subprocess.run(args, check=True, timeout=90, stdin=subprocess.DEVNULL)


def owned(path):
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
        raise ValueError("Unsafe file owner or permissions")


def query(path, op):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        sock.sendall((json.dumps({"op": op}) + "\n").encode())
        with sock.makefile("rb") as reader:
            return json.loads(reader.readline(8 * 1024 * 1024))["result"]


def idle(status, runtime, approvals):
    counts = [status["concurrency"]["active"], runtime["pendingApprovals"], runtime["pendingEvents"],
              runtime["pendingReceipts"], *runtime["cloudActive"].values()]
    return approvals == [] and all(type(n) is int and n == 0 for n in counts)


def inspect_launch_agent():
    result = subprocess.run(["/bin/launchctl", "print", DOMAIN], capture_output=True, timeout=5)
    if result.returncode == 113:
        return None
    result.check_returncode()
    return result.stdout.decode()


class Manager:
    def __init__(self, home, source, command=run, inspect_job=inspect_launch_agent):
        self.source = source
        self.run = command
        self.inspect_job = inspect_job
        self.base = home / "Library/Application Support/Agent Gateway"
        self.current = self.base / "runtime"
        self.optout = self.base / "runtime-removed"
        self.plist = home / "Library/LaunchAgents" / (LABEL + ".plist")
        self.link = home / ".local/bin/agrctl"
        self.socket = home / ".agent-gateway/control.sock"

    def validate(self, action):
        if self.plist.is_symlink() or self.current.is_symlink() or self.optout.is_symlink():
            raise ValueError("External installation")
        if self.plist.exists():
            owned(self.plist)
            plist = plistlib.loads(self.plist.read_bytes())
            if (plist.get("Label") != LABEL or plist.get("WorkingDirectory") != str(self.current)
                    or plist.get("ProgramArguments") != [str(self.current / "agrctl"), "serve"]):
                raise ValueError("External service")
        if self.link.is_symlink():
            if self.link.readlink() != self.current / "agrctl":
                raise ValueError("External command")
        elif self.link.exists():
            raise ValueError("External command")
        if action == "install":
            if self.plist.exists() or self.current.exists():
                raise ValueError("Already installed")
        else:
            owned(self.current)
            installed = self.current / "desktop-version"
            if action != "uninstall" and installed.exists():
                owned(installed)
                def version(file):
                    return tuple(map(int, file.read_text().strip().split(".")))
                if version(installed) > version(self.source / "desktop-version"):
                    raise ValueError("Refusing to downgrade Runtime")
            marker = self.current / "managed-v2"
            owned(marker)
            if not marker.is_file() or marker.read_text().strip() != "2":
                raise ValueError("Not managed")

    def drain(self):
        # Only stop the exact managed process after the last activity check.
        info = self.inspect_job()
        if info is None and not self.socket.exists():
            return False
        if not self.plist.exists() or not info or not self.socket.exists() or ("program = " + str(self.current / "agrctl")) not in [line.strip() for line in info.splitlines()]:
            raise Busy("Cannot establish ownership")
        owned(self.socket.parent)
        owned(self.socket)
        try:
            status = query(self.socket, "status")
            if not idle(status, query(self.socket, "runtime-status"), query(self.socket, "approvals")):
                raise Busy("Pending work")
            pid = status["pid"]
            if f"pid = {pid}" not in [line.strip() for line in info.splitlines()]:
                raise Busy("Service changed")
            reply = query(self.socket, "prepare-stop")
            if reply.get("ready") is not True or reply.get("pid") != pid:
                raise Busy("Not ready")
        except (OSError, KeyError, ValueError) as exc:
            raise Busy("Cannot verify service activity") from exc
        self.run("/bin/launchctl", "bootout", DOMAIN)
        for _ in range(160):
            if self.inspect_job() is None and not self.socket.exists():
                return True
            time.sleep(0.2)
        raise RuntimeError("Service did not stop")

    def binding_change(self):
        # A one-time disk migration. No legacy endpoint is accepted by the client.
        path = self.socket.parent / "runtime-binding.json"
        if not path.exists() and not path.is_symlink():
            return None
        owned(path.parent)
        owned(path)
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_nlink != 1 or st.st_size > 16384:
            raise ValueError("Unsafe binding")
        raw = path.read_bytes()
        data = json.loads(raw)
        url = urlsplit(data["endpoint"])
        if url.path.rstrip("/") != "/api/agent-gateway":
            return None
        if (not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
                or not (url.scheme == "https" or
                        (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}))):
            raise ValueError("Invalid binding origin")
        data["endpoint"] = urlunsplit((url.scheme, url.netloc, "/api/agent/v1", "", ""))
        return path, raw, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

    @staticmethod
    def replace_binding(path, before, after):
        owned(path)
        if path.read_bytes() != before:
            raise ValueError("Binding changed during upgrade")
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            stage = Path(folder) / "binding"
            with os.fdopen(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(after)
                stream.flush()
                os.fsync(stream.fileno())
            stage.replace(path)

    def apply(self, action):
        if action not in ("install", "upgrade", "repair", "uninstall"):
            raise ValueError("Unknown action")
        self.base.mkdir(parents=True, mode=0o700, exist_ok=True)
        owned(self.base)
        fd = os.open(self.base / "runtime.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+"), tempfile.TemporaryDirectory(dir=self.base) as temp:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.validate(action)
            stage, old = Path(temp) / "new", Path(temp) / "old"
            if action != "uninstall":
                shutil.copytree(self.source, stage, symlinks=True)
                stage.chmod(0o700)
                # Preserve optional SDKs only when their lock matches the payload.
                sdk = self.current / "sdk"
                if (sdk / "node_modules").is_dir() and not (sdk / "node_modules").is_symlink():
                    if (sdk / "package-lock.json").read_bytes() != (stage / "sdk/package-lock.json").read_bytes():
                        raise ValueError("SDK lock changed")
                    self.run("/bin/cp", "-cR", str(sdk / "node_modules"), str(stage / "sdk"))
                self.run(str(stage / "agrctl"), "--help")
            self.validate(action)
            plist = self.plist.read_bytes() if self.plist.exists() else None
            linked = self.link.is_symlink()
            change = self.binding_change() if action != "uninstall" else None
            migrated = False
            running = self.drain()
            if action == "uninstall":
                self.optout.touch(mode=0o600)
                self.plist.unlink(missing_ok=True)
                if linked:
                    self.link.unlink()
                self.current.rename(old)
                return
            if self.current.exists():
                self.current.rename(old)
            try:
                stage.rename(self.current)
                if change:
                    self.replace_binding(*change)
                    migrated = True
                self.run(str(self.current / "agrctl"), "install")
                self.optout.unlink(missing_ok=True)
            except BaseException:
                if self.current.exists():
                    if self.run is run and self.plist.exists() and self.inspect_job() is not None:
                        subprocess.run([self.current / "agrctl", "stop"], check=False, timeout=40)
                    self.current.rename(stage)
                if old.exists():
                    old.rename(self.current)
                if plist is not None:
                    self.plist.write_bytes(plist)
                else:
                    self.plist.unlink(missing_ok=True)
                if not linked and self.link.is_symlink() and self.link.readlink() == self.current / "agrctl":
                    self.link.unlink()
                if migrated:
                    path, before, after = change
                    self.replace_binding(path, after, before)
                if running:
                    self.run(str(self.current / "agrctl"), "start")
                raise


if __name__ == "__main__":
    os.umask(0o077)
    try:
        Manager(Path.home(), Path(__file__).resolve().parent).apply(sys.argv[1])
    except (Busy, BlockingIOError):
        sys.exit(75)
