#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python_bin="$project_root/.venv/bin/python"
if [[ ! -x "$python_bin" ]]; then
  echo "Sentinel Python environment not found at $python_bin" >&2
  exit 1
fi

"$python_bin" -m uvicorn app.main:app --app-dir "$project_root/backend" --host 127.0.0.1 --port 8000 --reload &
api_pid=$!
trap 'kill "$api_pid"' EXIT
(cd "$project_root/frontend" && npm run dev)
