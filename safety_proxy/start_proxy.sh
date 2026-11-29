#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$ROOT_DIR/datacenter/code/.venv/bin/python"
ENV_FILE="$ROOT_DIR/datacenter/code/local-deploy/.env"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

export CONTROLLER_URL="${CONTROLLER_URL:-http://127.0.0.1:${CONTROLLER_PORT:-6060}}"
export PROXY_HOST="${PROXY_HOST:-127.0.0.1}"
export PROXY_PORT="${PROXY_PORT:-8080}"
export WATCHDOG_ENABLED="${WATCHDOG_ENABLED:-1}"
export PYTHONPATH="$ROOT_DIR"

if [[ -x "$VENV_PY" ]]; then
  exec "$VENV_PY" -m safety_proxy.app
else
  exec python3 -m safety_proxy.app
fi
