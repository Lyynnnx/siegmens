#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$ROOT_DIR/datacenter/code/.venv/bin/python"
ENV_FILE="$ROOT_DIR/datacenter/code/local-deploy/.env"
HERMES_DIR="$ROOT_DIR/HackaTUM11-Agent-VM-Package/agent_hermes"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

export AGENT_BASE_URL="${AGENT_BASE_URL:-http://127.0.0.1:${PROXY_PORT:-8080}}"
export AGENT_TOKEN="${AGENT_TOKEN:-${CONTROLLER_AUTH_TOKEN:-}}"
export OLLAMA_HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"
export OLLAMA_MODEL="${OLLAMA_MODEL:-hermes3:3b}"

cd "$HERMES_DIR"
if [[ -x "$VENV_PY" ]]; then
  exec "$VENV_PY" hermes_agent.py "$@"
else
  exec python3 hermes_agent.py "$@"
fi
