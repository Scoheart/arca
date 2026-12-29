#!/bin/sh
set -eu

label=${1:-final}
case "$label" in
  baseline|final) ;;
  *) echo "usage: tests/runtime_coverage.sh [baseline|final]" >&2; exit 2 ;;
esac

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
artifact_root="$repo_root/.build/coverage"
mkdir -p "$artifact_root"
coverage_file="$artifact_root/.coverage-$label"
json_path="$artifact_root/$label.json"
report_path="$artifact_root/$label-report.txt"
sdk_dir="$HOME/.local/share/uv/tools/freehand-ai/lib/python3.12/site-packages"
schema_dir="${AGW_CODEX_PROTOCOL_SCHEMA_DIR:-$repo_root/transport/target/vendor/codex/codex-rs/app-server-protocol/schema/json}"

cd "$repo_root"
FREEHAND_SDK_DIR="$sdk_dir" \
PYTHONPATH="$sdk_dir" \
JOSE_MODULE="$repo_root/sdk/node_modules/jose/dist/webapi/index.js" \
AGW_CODEX_PROTOCOL_SCHEMA_DIR="$schema_dir" \
COVERAGE_FILE="$coverage_file" \
  uv run --no-project --with coverage --with jwcrypto --python 3.12 \
  coverage run --branch --source=agw -m unittest discover -s tests -v

COVERAGE_FILE="$coverage_file" uv run --no-project --with coverage --python 3.12 \
  coverage json --pretty-print -o "$json_path"

python3 -B - "$json_path" "$report_path" <<'PY'
import json
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text())
runtime = data["files"]["agw/runtime.py"]["summary"]
all_agw = data["totals"]
text = "\n".join((
    "Agent Gateway coverage (coverage.py --branch)",
    f"agw/runtime.py statements: {runtime['covered_lines']}/{runtime['num_statements']} ({runtime['percent_statements_covered']:.2f}%)",
    f"agw/runtime.py branches: {runtime['covered_branches']}/{runtime['num_branches']} ({runtime['percent_branches_covered']:.2f}%)",
    f"all agw/*.py statements: {all_agw['covered_lines']}/{all_agw['num_statements']} ({all_agw['percent_statements_covered']:.2f}%)",
    f"all agw/*.py branches: {all_agw['covered_branches']}/{all_agw['num_branches']} ({all_agw['percent_branches_covered']:.2f}%)",
    "",
))
Path(sys.argv[2]).write_text(text)
print(text, end="")
PY

python3 -B -c 'from pathlib import Path; import sys; Path(sys.argv[1]).unlink(missing_ok=True)' "$coverage_file"
