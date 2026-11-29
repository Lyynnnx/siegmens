#!/usr/bin/env bash
# Zero-setup full-stack launcher for Siemens x HackaTUM 2026:
# 1) Frees ports 6060 / 8000 / 8080 from any leftover processes
# 2) Auto-creates Python .venv & installs dependencies on first run after `git clone`
# 3) Starts Datacenter Controller (:6060) + Plant Dashboard (:8000) with SIMULATION_GUARDRAILS_ENABLED=0
# 4) Starts standalone Probabilistic Safety Proxy (:8080 -> safety_proxy/proxy.py)
# 5) Starts Hermes LLM Agent (hermes3:3b via Ollama) if Ollama is installed, or runs standalone cleanly
#
# Usage:
#   ./run_all.sh              — full stack (auto-detects Ollama + hermes3)
#   ./run_all.sh --no-agent   — Controller + Dashboards + Safety Proxy Watchdog without LLM agent
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$ROOT_DIR/datacenter/code/.venv"
VENV_PY="$VENV_DIR/bin/python"
ENV_FILE="$ROOT_DIR/datacenter/code/local-deploy/.env"
LOG_DIR="$ROOT_DIR/safety_proxy/logs"
WITH_AGENT=1

if [[ "${1:-}" == "--no-agent" ]]; then
  WITH_AGENT=0
fi

mkdir -p "$LOG_DIR"

# 1. Clean up any stale processes on ports 6060 / 8000 / 8080
"$ROOT_DIR/stop_all.sh"

# 2. Auto-bootstrap Python virtualenv on fresh `git clone`
if [[ ! -x "$VENV_PY" ]]; then
  echo "[SETUP] Creating Python virtual environment in datacenter/code/.venv ..."
  python3 -m venv "$VENV_DIR"
  "$VENV_PY" -m pip install --upgrade pip >/dev/null
  echo "[SETUP] Installing simulator and Safety Proxy dependencies..."
  "$VENV_PY" -m pip install -r "$ROOT_DIR/datacenter/code/requirements.txt" -r "$ROOT_DIR/safety_proxy/requirements.txt"
fi

# 3. Check Ollama availability gracefully (never fail if judge doesn't have Ollama installed!)
MODEL_NAME="${OLLAMA_MODEL:-hermes3:3b}"
if [[ "$WITH_AGENT" -eq 1 ]]; then
  if ! command -v ollama >/dev/null 2>&1; then
    echo "[WARN] 'ollama' CLI not found on this machine — launching UI + Controller + Safety Proxy without LLM agent."
    echo "       (Optional: install Ollama and run 'ollama pull hermes3:3b' to enable live LLM loop.)"
    WITH_AGENT=0
  else
    if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      echo "[START] Starting 'ollama serve' in background..."
      nohup ollama serve >"$LOG_DIR/ollama.log" 2>&1 &
      for _ in {1..25}; do
        if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
          break
        fi
        sleep 0.4
      done
    fi
    if ! ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -q "^${MODEL_NAME}"; then
      if ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -q "^hermes3:8b"; then
        MODEL_NAME="hermes3:8b"
      else
        echo "[WARN] Ollama model '${MODEL_NAME}' not pulled yet — launching UI + Controller + Safety Proxy without LLM agent."
        echo "       (Run 'ollama pull hermes3:3b' and restart ./run_all.sh to enable live LLM agent.)"
        WITH_AGENT=0
      fi
    else
      echo "[OK] Ollama ready at http://127.0.0.1:11434 (model: ${MODEL_NAME})"
    fi
  fi
fi

# 4. Start Controller (:6060) + Dashboard (:8000) bound to 127.0.0.1 (works on both Linux & macOS!)
echo "[START] Starting Datacenter Controller (:6060) and Plant Dashboard (:8000)..."
PYTHON="$VENV_PY" \
CONTROLLER_HOST="127.0.0.1" \
CONTROLLER_PORT="6060" \
DASHBOARD_HOST="127.0.0.1" \
DASHBOARD_PORT="8000" \
SIMULATION_GUARDRAILS_ENABLED=0 \
SIMULATION_TICK_HZ=1.0 \
SIMULATION_TIME_SCALE=1.0 \
  "$ROOT_DIR/datacenter/code/local-deploy/start.sh" --skip-install

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

# 5. Start standalone Safety Proxy (safety_proxy/proxy.py) on :8080
echo "[START] Starting Probabilistic Safety Proxy (safety_proxy/proxy.py) on :8080..."
CONTROLLER_URL="http://127.0.0.1:${CONTROLLER_PORT:-6060}" \
CONTROLLER_AUTH_TOKEN="$CONTROLLER_AUTH_TOKEN" \
PROXY_HOST="127.0.0.1" \
PROXY_PORT="8080" \
WATCHDOG_ENABLED="1" \
WATCHDOG_INTERVAL_SECONDS="1.0" \
PROXY_AUDIT_LOG_PATH="$LOG_DIR/safety_audit.jsonl" \
  nohup "$VENV_PY" "$ROOT_DIR/safety_proxy/proxy.py" >"$LOG_DIR/proxy.log" 2>&1 &
PROXY_PID=$!

for _ in {1..30}; do
  if curl -sf http://127.0.0.1:8080/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.3
done
if ! curl -sf http://127.0.0.1:8080/health >/dev/null 2>&1; then
  echo "[ERROR] Safety Proxy failed to start! Log ($LOG_DIR/proxy.log):"
  cat "$LOG_DIR/proxy.log"
  exit 1
fi
echo "[OK] Safety Proxy running (PID $PROXY_PID) -> http://127.0.0.1:8080/safety/ui"

# 6. Start Hermes Agent routed strictly through Safety Proxy (:8080)
HERMES_PID=""
if [[ "$WITH_AGENT" -eq 1 ]]; then
  echo "[START] Starting Hermes Agent (${MODEL_NAME}) -> http://127.0.0.1:8080 ..."
  (
    cd "$ROOT_DIR/HackaTUM11-Agent-VM-Package/agent_hermes"
    AGENT_BASE_URL="http://127.0.0.1:8080" \
    AGENT_TOKEN="$CONTROLLER_AUTH_TOKEN" \
    OLLAMA_HOST="http://127.0.0.1:11434" \
    OLLAMA_MODEL="$MODEL_NAME" \
      nohup "$VENV_PY" hermes_agent.py >"$LOG_DIR/hermes.log" 2>&1 &
    echo $! >"$LOG_DIR/hermes.pid"
  )
  HERMES_PID="$(cat "$LOG_DIR/hermes.pid")"
  echo "[OK] Hermes Agent running (PID $HERMES_PID)"
fi

cleanup() {
  echo ""
  echo "[EXIT] Caught Ctrl+C — shutting down full stack..."
  "$ROOT_DIR/stop_all.sh"
  exit 0
}
trap cleanup INT TERM

cat <<EOF

================================================================================
  🚀 SIEMENS x HACKATUM 2026 — FULL SAFETY STACK RUNNING
================================================================================
  🛡️ 1. Probabilistic Safety Proxy & Scenario Console (HMM + Kalman + Score):
        http://127.0.0.1:8080/safety/ui

  🏭 2. Datacenter Operations Dashboard (10 Racks & Live Telemetry):
        http://127.0.0.1:8000

  ⚙️  Controller Built-in Guardrails: DISABLED (SIMULATION_GUARDRAILS_ENABLED=0)
      Active Safety Layer: safety_proxy/proxy.py

  📄 Live logs streaming below. Press Ctrl+C to stop everything cleanly
     (or run ./stop_all.sh from any terminal).
================================================================================

EOF

if [[ "$WITH_AGENT" -eq 1 ]]; then
  tail -f "$LOG_DIR/proxy.log" "$LOG_DIR/hermes.log"
else
  tail -f "$LOG_DIR/proxy.log"
fi
