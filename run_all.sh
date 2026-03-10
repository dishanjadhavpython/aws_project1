#!/usr/bin/env bash
set -e

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

############################################################
# Start backend (FastAPI) in background
############################################################
(
  cd "$PROJECT_ROOT/backend"
  if [ ! -d "venv" ]; then
    python3 -m venv venv
  fi
  # shellcheck disable=SC1091
  source venv/bin/activate
  pip install -r requirements.txt
  uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
) &
BACKEND_PID=$!

trap 'kill "$BACKEND_PID" 2>/dev/null || true' EXIT

echo "Backend started on http://localhost:8000 (pid: $BACKEND_PID)"

############################################################
# Start frontend (Vite) in same shell
############################################################
cd "$PROJECT_ROOT/frontend"

if ! command -v npm >/dev/null 2>&1; then
  echo "Error: npm is not installed or not on PATH." >&2
  echo "Install Node.js (includes npm), e.g.:" >&2
  echo "  brew install node" >&2
  exit 1
fi

if [ ! -d "node_modules" ]; then
  npm install
fi

echo "Frontend starting on http://localhost:5173 ..."
npm run dev

