"""Private macOS package. Run .venv/bin/python distribution.py build OUTPUT [--app DEV_APP].
The staged Runtime also supports install, upgrade and rollback without the desktop.
"""
import argparse
import fcntl
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
MARK = "managed-v2"


def managed(path):
    return (not path.is_symlink() and (path / MARK).is_file()
            and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o022)


def activate(current, stage, start):
    if not managed(stage) or current.is_symlink() or (current.exists() and not managed(current)):
        raise ValueError("Unmanaged runtime")
    previous = current.with_name("previous")
    backup = current.with_name("backup-" + uuid.uuid4().hex)
    if current.exists():
        current.rename(backup)
    try:
        stage.rename(current)
        start()
    except BaseException:
        if current.exists():
            current.rename(stage)
        if backup.exists():
            backup.rename(current)
            start()
        raise
    if backup.exists():
        if previous.exists():
            previous.rename(current.with_name("retired-" + uuid.uuid4().hex))
        backup.rename(previous)


def build(target, app):
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Build with the project's Python 3.12 venv")
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    dest = target / "Runtime"
    dest.mkdir(mode=0o700)
    exclude = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".env*", ".npmrc")
    for name in ("agrctl", "config.example.toml", "distribution.py", "transport/COMPAT_VERSION",
                 "transport/target/debug/agw-transport"):
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, dest / name)
    for name in ("agw", "sdk"):
        shutil.copytree(ROOT / name, dest / name, symlinks=True, ignore=exclude)
    python = dest / ".venv"
    shutil.copytree(sys.base_prefix, python, symlinks=True, ignore=exclude)
    packages = "lib/python3.12/site-packages"
    shutil.copytree(Path(sys.prefix) / packages, python / packages, dirs_exist_ok=True, ignore=exclude)
    for f in dest.rglob("*"):
        if f.is_symlink() and (f.readlink().is_absolute() or not f.resolve().is_relative_to(dest)):
            raise ValueError("Nonportable package link: " + str(f.relative_to(dest)))
    (dest / MARK).write_text("2\n")
    subprocess.run([dest / "agrctl", "--help"], check=True, stdout=subprocess.DEVNULL)
    if app:
        companion = target / app.name
        subprocess.run(["/usr/bin/ditto", app, companion], check=True)
        resource = companion / "Contents/Resources/Runtime"
        dest.rename(resource)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", companion], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", companion], check=True)


def deployment(action):
    home = Path.home()
    base = home / "Library/Application Support/Agent Gateway"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if base.is_symlink() or base.stat().st_uid != os.getuid() or base.stat().st_mode & 0o022:
        raise ValueError("Unsafe runtime directory")
    current = base / "runtime"
    plist = home / "Library/LaunchAgents/dev.scoheart.agent-gateway.plist"
    with (base / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if plist.is_symlink() or (plist.exists() and
                plistlib.loads(plist.read_bytes()).get("WorkingDirectory") != str(current)):
            raise ValueError("Keep the existing external installation")
        if action == "install" and (current.exists() or plist.exists()):
            raise ValueError("Already installed")
        if action != "install" and not managed(current):
            raise ValueError("No managed installation")
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "runtime"
            source = base / "previous" if action == "rollback" else ROOT
            if not managed(source):
                raise ValueError("Missing managed source")
            shutil.copytree(source, stage, symlinks=True)
            subprocess.run([stage / "agrctl", "--help"], check=True, stdout=subprocess.DEVNULL)
            if current.exists() and (home / ".agent-gateway/control.sock").exists():
                raise RuntimeError("Stop the service safely before updating")
            def start():
                try:
                    subprocess.run([current / "agrctl", "install"], check=True)
                except BaseException:
                    subprocess.run([current / "agrctl", "stop"], check=False)
                    raise
            activate(current, stage, start)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "install", "upgrade", "rollback"))
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--app", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(args.output.resolve(), args.app)
    else:
        deployment(args.action)
