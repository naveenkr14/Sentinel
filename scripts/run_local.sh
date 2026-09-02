#!/usr/bin/env bash
set -euo pipefail

uvicorn app.main:app --app-dir backend --reload &
api_pid=$!
trap 'kill "$api_pid"' EXIT
(cd frontend && npm run dev)
