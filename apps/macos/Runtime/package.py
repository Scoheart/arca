"""Build the Desktop-only payload from reviewed sources and an isolated Python environment."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "runtime.lock.json").read_text())
PROJECT = HERE.parents[2]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(args, folder):
    source = PROJECT / "apps/runtime"
    target = folder / "Runtime"
    target.mkdir(mode=0o700)
    names = [p.relative_to(source).as_posix() for part in ("agw", "sdk")
             for p in sorted((source / part).iterdir()) if p.is_file()]
    paths = [n for n in names if n.endswith((".py", ".mjs"))]
    paths += ["agrctl", "config.example.toml", "transport/COMPAT_VERSION", "sdk/package.json", "sdk/package-lock.json"]
    for name in paths:
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)
    shutil.copyfile(source / "agw/registry.json", target / "agw/registry.json")
    (target / "agrctl").chmod(0o755)
    shutil.copyfile(HERE / "manage.py", target / "manage.py")
    (target / "managed-v2").write_text("2\n")
    (target / "desktop-version").write_text((PROJECT / "version.txt").read_text())
    directory = json.loads((PROJECT / "packages/data/gateway-directory.json").read_bytes())
    projection = json.loads((target / "agw/registry.json").read_bytes())
    if any(directory[k] != v for k, v in projection.items()):
        raise ValueError("Desktop and Runtime must share the same Registry")
    binary = target / "transport/target/debug/agw-transport"
    binary.parent.mkdir(parents=True)
    for name, expected in LOCK["inputs"].items():
        if digest(source / "transport" / name) != expected:
            raise ValueError("Transport source changed: " + name)
    if digest(args.binary) != LOCK["transport"]:
        raise ValueError("Transport differs from the reviewed arm64 build")
    shutil.copyfile(args.binary, binary)
    binary.chmod(0o755)
    for name in ["LICENSE", "NOTICE"]:
        shutil.copyfile(source / "transport" / name, target / "transport" / name)
    (target / "transport/MODIFICATIONS").write_text("Agent Gateway transport derived from Codex. Local changes include version reporting and sync metadata.\n")
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise ValueError("Use the locked Runtime Python 3.12 environment")
    py = target / ".venv"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".env*", "site-packages", "idle3*", "pip*",
                                    "*-config", "config-3.12*", "pkgconfig", "pydoc*")
    shutil.copytree(Path(sys.base_prefix) / "lib", py / "lib", symlinks=True, ignore=ignore)
    (py / "bin").mkdir()
    shutil.copy2(Path(sys.base_prefix) / "bin/python3.12", py / "bin/python")
    library = py / "lib/libpython3.12.dylib"
    subprocess.run(["/usr/bin/install_name_tool", "-id", "@rpath/libpython3.12.dylib", library], check=True)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", library], check=True)
    for config in (py / "lib/python3.12").glob("_sysconfigdata*.py"):
        config.write_text(config.read_text().replace(sys.base_prefix, "/usr/local"))
    site = "lib/python3.12/site-packages"
    packages = Path(sys.prefix) / site
    expected = tomllib.loads((source / "uv.lock").read_text())["package"]
    for pkg in expected:
        if pkg["name"] in {"scoheart-agent-gateway-runtime", "colorama"}:
            continue
        dist = importlib.metadata.distribution(pkg["name"])
        if dist.version != pkg["version"]:
            raise ValueError("Unexpected dependency version: " + pkg["name"])
        for file in dist.files:
            if ".." in file.parts or file.suffix == ".pyc" or file.name in {"direct_url.json", "uv_cache.json"}:
                continue
            src = Path(file.locate()).resolve()
            src.relative_to(packages.resolve())
            dest = py / site / src.relative_to(packages.resolve())
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    for entry in target.rglob("*"):
        if entry.is_symlink():
            if entry.readlink().is_absolute() or not entry.resolve().is_relative_to(target):
                raise ValueError("Nonportable link")
        elif entry.is_file():
            if b"/Users/" + Path.home().name.encode() in entry.read_bytes():
                raise ValueError("Local user path in " + str(entry.relative_to(target)))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder)}
    subprocess.run([target / "agrctl", "--help"], check=True, env=env, stdout=subprocess.DEVNULL)
    subprocess.run([target / "agrctl", "init"], check=True, env=env, stdout=subprocess.DEVNULL)
    def clean(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        return info
    with tarfile.open(args.output, "w:gz", compresslevel=5) as archive:
        archive.add(target, arcname="Runtime", filter=clean)
    print("Runtime archive", args.output.stat().st_size, digest(args.output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ["binary", "output"]:
        parser.add_argument(name, type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        build(parser.parse_args(), Path(tmp))
