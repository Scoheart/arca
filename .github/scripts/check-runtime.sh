#!/bin/bash
set -euo pipefail
[[ -s "$1" ]]
temp=$(mktemp -d /private/tmp/agw-check.XXXXXXXX)
trap 'rm -rf "$temp"' EXIT
tar -xzf "$1" -C "$temp"
cd "$temp/Runtime"
[[ $(cat desktop-version) == "$2" && $(cat managed-v2) == 2 ]]
for file in manage.py agw/registry.json sdk/package-lock.json config.example.toml; do test -s "$file"; done
test ! -e sdk/node_modules
test ! -e config.toml
for binary in .venv/bin/python transport/target/debug/agw-transport; do
  test -x "$binary"
  /usr/bin/lipo -verify_arch arm64 "$binary"
  /usr/bin/codesign --verify --strict "$binary"
done
env -i HOME="$temp/home" PATH=/usr/bin:/bin ./agrctl --help >/dev/null
env -i HOME="$temp/home" PATH=/usr/bin:/bin ./agrctl init >/dev/null
test -s "$temp/home/.agent-gateway/config.toml"
echo "Desktop Runtime payload verified"
# Exercise the packaged interpreter, daemon and native transport without registering a login item.
env -i HOME="$temp/home" PATH=/usr/bin:/bin CODEX_HOME="$temp/home/.codex" .venv/bin/python -E -s -B - <<'PY'
from pathlib import Path
import subprocess
import time
import manage

endpoint = Path.home() / ".agent-gateway/control.sock"
child = subprocess.Popen(["./agrctl", "serve"], stdin=subprocess.DEVNULL)
try:
    for _ in range(100):
        if child.poll() is not None:
            raise RuntimeError("Runtime exited before the health check")
        if endpoint.exists():
            status = manage.query(endpoint, "status")
            if status["pid"] != child.pid:
                raise RuntimeError("Unexpected test service")
            if status["transport"]:
                break
        time.sleep(0.1)
    else:
        raise RuntimeError("Bundled transport was unavailable")
    if not manage.idle(status, manage.query(endpoint, "runtime-status"), manage.query(endpoint, "approvals")):
        raise RuntimeError("Newly installed Runtime was not idle")
    print("Isolated Runtime service verified")
finally:
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
PY
