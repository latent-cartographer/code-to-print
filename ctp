#!/bin/sh
set -eu
root="$(CDPATH= cd -P "$(dirname "$0")" && pwd)"
if [ ! -x "$root/.venv/bin/python" ]; then
  echo "Missing local Python. Run uv sync --frozen --project \"$root\" --python 3.11" >&2
  exit 2
fi
exec "$root/.venv/bin/python" -B "$root/scripts/workflow.py" "$@"
