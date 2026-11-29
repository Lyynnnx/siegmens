#!/usr/bin/env bash
# Cleanly stops Hermes Agent, Safety Proxy (:8080), Dashboard (:8000), and Controller (:6060)
# across both Linux (ss) and macOS/BSD (lsof).
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[STOP] Stopping Hermes Agent and Safety Proxy..."
pkill -f "hermes_agent.py" 2>/dev/null || true
pkill -f "safety_proxy/proxy.py" 2>/dev/null || true
pkill -f "safety_proxy.app" 2>/dev/null || true

if [[ -x "$ROOT_DIR/datacenter/code/local-deploy/stop.sh" ]]; then
  "$ROOT_DIR/datacenter/code/local-deploy/stop.sh" >/dev/null 2>&1 || true
fi

find_port_pids() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltnp "sport = :${port}" 2>/dev/null | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true
  elif command -v lsof >/dev/null 2>&1; then
    lsof -ti tcp:"${port}" -sTCP:LISTEN 2>/dev/null | sort -u || true
  fi
}

kill_port() {
  local port="$1"
  local pids
  pids="$(find_port_pids "$port")"
  if [[ -n "$pids" ]]; then
    for pid in $pids; do
      echo "[STOP] Releasing port :${port} (PID ${pid})..."
      kill "$pid" 2>/dev/null || true
    done
    sleep 0.6
    pids="$(find_port_pids "$port")"
    for pid in $pids; do
      kill -9 "$pid" 2>/dev/null || true
    done
  fi
}

kill_port 8080
kill_port 8000
kill_port 6060

rm -f "$ROOT_DIR/datacenter/code/local-deploy/controller.pid" \
      "$ROOT_DIR/datacenter/code/local-deploy/dashboard.pid" 2>/dev/null || true

echo "[STOP] All services stopped. Ports 6060 / 8000 / 8080 are free."
