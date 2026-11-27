#!/usr/bin/env bash
#
# Start RIAF_v2 (the local CodeKB build) on http://localhost:8000 (this machine only).
#
#   1. Creates .env from .env.local.example on first run (demo mode).
#   2. Installs the backend's Python packages with uv.
#   3. Builds the console if no built copy is present (needs Node.js 22+).
#   4. Starts the app. Ctrl-C stops it.
#
# Needs: git and uv (https://docs.astral.sh/uv/). No AWS account, no Docker.
#
# Usage:  ./scripts/run-local.sh            PORT=8080 ./scripts/run-local.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8000}"

command -v uv >/dev/null 2>&1 || {
  echo "uv is not installed. Install it from https://docs.astral.sh/uv/ and run this again." >&2
  exit 1
}
command -v git >/dev/null 2>&1 || { echo "git is not installed." >&2; exit 1; }

if [ ! -f "$ROOT/.env" ]; then
  cp "$ROOT/.env.local.example" "$ROOT/.env"
  echo "Created .env in demo mode. Edit it to use a real AI model."
fi

cd "$ROOT/backend"
echo "Installing Python packages (first run takes a few minutes)..."
uv sync --python 3.12 --quiet

if [ ! -f "$ROOT/backend/src/static/dist/index.html" ]; then
  command -v npm >/dev/null 2>&1 || {
    echo "The console is not built and npm is not installed. Install Node.js 22+ and run this again." >&2
    exit 1
  }
  echo "Building the console..."
  (cd "$ROOT/frontend" && npm ci --no-audit --no-fund --silent && npm run build --silent)
  rm -rf "$ROOT/backend/src/static/dist"
  mkdir -p "$ROOT/backend/src/static"
  cp -r "$ROOT/frontend/build" "$ROOT/backend/src/static/dist"
fi

export CODEKB_DOTENV="$ROOT/.env"
export CODEKB_LOCAL_MODE="${CODEKB_LOCAL_MODE:-true}"
echo "RIAF_v2 is starting on http://localhost:$PORT"
exec uv run uvicorn src.api.app:app --host 127.0.0.1 --port "$PORT"
