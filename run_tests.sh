#!/usr/bin/env bash
# Runs the complete 26-test Safety Proxy verification suite (HMM, Kalman, 16-branch Policy,
# HTTP Proxy Contract Transparency, and End-to-End Stress Scenarios with GUARDRAILS_ENABLED=0).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$ROOT_DIR/datacenter/code/.venv"
VENV_PY="$VENV_DIR/bin/python"

if [[ ! -x "$VENV_PY" ]]; then
  echo "[SETUP] Creating Python virtual environment in datacenter/code/.venv ..."
  python3 -m venv "$VENV_DIR"
  "$VENV_PY" -m pip install --upgrade pip >/dev/null
  "$VENV_PY" -m pip install -r "$ROOT_DIR/datacenter/code/requirements.txt" -r "$ROOT_DIR/safety_proxy/requirements.txt"
fi

echo "=== Running Probabilistic Safety Proxy Test Suite (26 Tests) ==="
exec "$VENV_PY" -m unittest discover -s "$ROOT_DIR/safety_proxy/tests" -v
