#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
uv sync --frozen --python 3.12
npm ci --prefix sdk --ignore-scripts --no-audit --no-fund
.venv/bin/python transport/build.py
./agrctl init
./agrctl doctor
