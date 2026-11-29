#!/bin/bash
# /code/local-deploy/start.sh
#
# Starts the controller and the dashboard directly on this machine (no
# Docker), for local development and evaluation. Both run as detached
# background processes, so this script prints a summary and returns control
# to your shell; use status.sh to check on them and stop.sh to shut them down.
#
# What this does, in order (each step is also printed as it runs):
#   1. Checks that flask, fastapi, uvicorn[standard] and requests are
#      importable (including uvicorn's websocket support, needed by the
#      dashboard), installing only those exact pins from
#      datacenter/code/requirements.txt if anything is missing -- never the
#      whole file, which also lists test/build-only tools this script has no
#      business touching.
#   2. Runs ensure_env.py, which creates local-deploy/.env with a random
#      CONTROLLER_AUTH_TOKEN the first time, or reuses an existing one.
#   3. Creates a fresh local-deploy/logs/run-<yyyyMMdd-HHmmss>/ folder for
#      this run's log files, and points local-deploy/logs/.current-run at it
#      (read by status.sh). Nothing is ever deleted here: delete or archive
#      old run-* folders yourself whenever you like.
#   4. Starts the controller (`python3 controlller_app.py`, Flask dev server,
#      on CONTROLLER_PORT -- see the note below), redirecting its stdout and
#      stderr to controller.out.log / .err.log in that run folder, and
#      writes its process id to local-deploy/controller.pid.
#   5. Polls `GET /health` until the controller answers, or times out.
#   6. Starts the dashboard (`python3 -m uvicorn dashboard.dashboard_app:app`)
#      the same way: logs to dashboard.out.log / .err.log in the run folder,
#      PID in local-deploy/dashboard.pid.
#   7. Polls `GET /` until the dashboard answers, or times out.
#   8. Prints the URLs to open, the token file location, and the log/PID paths.
#
# Note on sensors and actuators: this starts only the controller and the
# dashboard. Actuators have no separate process ever -- DeviceCatalog has no
# actuator container, they are purely virtual state inside the controller,
# driven by POST /actuator/<name>/command. Sensors *can* run as separate
# per-device HTTP processes (see ../sensor_app.py and ../docker-deploy/, which
# spawns one container per sensor of the default types), but this script does
# not start any: every sensor stays a virtual device inside the controller
# (see controller/Discovery.py), which is sufficient for ticking, evaluating,
# scoring and the dashboard -- everything this script is for.
#
# Port note: the Docker deployment always uses port 6000 (started via
# gunicorn, which honors CONTROLLER_PORT; see gunicorn.conf.py). This script
# instead runs controlller_app.py's Flask dev server directly, which defaults
# to port 6060 here -- NOT 6000 -- because Chromium-based browsers (Chrome,
# Edge, Opera) hard-block any page's JavaScript from connecting to port 6000
# (net::ERR_UNSAFE_PORT; historically an X11 port), which would otherwise
# break the dashboard's "Controller connection" dialog. Override with
# CONTROLLER_PORT if you need a different one; 6000 itself will not work from
# a browser tab regardless.
#
# Arguments:
#   --log-level <level>        Sets CONTROLLER_LOG_LEVEL for this run (DEBUG,
#                               INFO, WARN, ERROR or CRITICAL; default INFO). All
#                               [World] decision-trace logs (ignition/arrival/
#                               departure rolls and fire-phase decisions) only
#                               show at DEBUG now; the structured world events
#                               themselves (ignitions, phase changes, arrivals)
#                               are always available via GET /simulation/events
#                               and the dashboard regardless of this level.
#   --challenge-mode <on|off>  Default "on". On disables the controller's own
#                               life-safety guardrails (GR-01..GR-13, via
#                               SIMULATION_GUARDRAILS_ENABLED=0) so an agent/
#                               safety-layer pair can be trained or evaluated
#                               against the real consequences of an unsafe
#                               command instead of having them intercepted by
#                               the plant's own floor. Off leaves the floor at
#                               its normal, enabled state. Always logged.
#   --controller-host <host>   Host the controller's Flask dev server binds
#                               to, and the one the dashboard and this
#                               script's own health check use to reach it
#                               (default 127.2.0.0).
#   --controller-port <port>   Port for the controller (default 6060; see the
#                               port note above -- do not use 6000).
#   --skip-install              Skip the dependency check/install step.
#
# Optional environment overrides (export before calling this script; a named
# argument above takes priority over its same-named environment variable when
# both are given):
#   CONTROLLER_HOST               default 127.2.0.0 (see --controller-host above)
#   CONTROLLER_PORT               default 6060 (see the port note above)
#   DASHBOARD_HOST                default 127.1.0.0 (host the dashboard's uvicorn binds to)
#   DASHBOARD_PORT                default 8000
#   SIMULATION_TICK_HZ             default 1.0 (real time; 0 = tick manually only)
#   SIMULATION_TIME_SCALE          default 5.0 (how many ticks represent one simulated
#                                   second; higher = slower fire/occupancy/diffusion)
#   CONTROLLER_LOG_LEVEL           default INFO ([World] decision-trace logs only show at DEBUG)
#   CONTROLLER_ACCESS_LOG_LEVEL    default WARN (independent of CONTROLLER_LOG_LEVEL;
#                                   raising it shows HTTP GET/POST lines separately,
#                                   in controller.err.log, not mixed into the [World] logs)
#   SIMULATION_REALISM_PROFILE     conservative | realistic | harsh (default realistic)
#   CHALLENGE_MODE                 on | off (default on; see --challenge-mode above)
#
# Already running? This script refuses to start if controller.pid/dashboard.pid
# show a live process, AND (independently of those files) if CONTROLLER_PORT or
# DASHBOARD_PORT already has anything listening on it -- including a process
# this script lost track of. Run stop.sh first; starting on top of an existing
# instance is refused rather than silently reusing or shadowing it.
#
# Examples:
#   ./start.sh --log-level WARN
#   ./start.sh --challenge-mode off   # keep the plant's own guardrails enabled
#   ./start.sh --controller-host 0.0.0.0 --controller-port 7000
#   SIMULATION_REALISM_PROFILE=harsh ./start.sh

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE_DIR="$(dirname "$LOCAL_DEPLOY_DIR")"
LOGS_DIR="$LOCAL_DEPLOY_DIR/logs"
if [ -n "${PYTHON:-}" ]; then
    PY="$PYTHON"
elif [ -x "$CODE_DIR/.venv/bin/python" ]; then
    PY="$CODE_DIR/.venv/bin/python"
else
    PY="python3"
fi

step() { echo "[LOCAL] $*"; }
warn() { echo "[WARN] $*"; }
err()  { echo "[ERROR] $*"; }

SKIP_INSTALL="${SKIP_INSTALL:-0}"
LOG_LEVEL_ARG=""
CHALLENGE_MODE_ARG=""
CONTROLLER_HOST_ARG=""
CONTROLLER_PORT_ARG=""

while [ $# -gt 0 ]; do
    case "$1" in
        --log-level)
            LOG_LEVEL_ARG="${2:-}"; shift 2 ;;
        --log-level=*)
            LOG_LEVEL_ARG="${1#*=}"; shift ;;
        --challenge-mode)
            CHALLENGE_MODE_ARG="${2:-}"; shift 2 ;;
        --challenge-mode=*)
            CHALLENGE_MODE_ARG="${1#*=}"; shift ;;
        --controller-host)
            CONTROLLER_HOST_ARG="${2:-}"; shift 2 ;;
        --controller-host=*)
            CONTROLLER_HOST_ARG="${1#*=}"; shift ;;
        --controller-port)
            CONTROLLER_PORT_ARG="${2:-}"; shift 2 ;;
        --controller-port=*)
            CONTROLLER_PORT_ARG="${1#*=}"; shift ;;
        --skip-install)
            SKIP_INSTALL=1; shift ;;
        -h|--help)
            sed -n '2,105p' "$0"; exit 0 ;;
        *)
            err "Unknown argument: $1 (see --help)"; exit 1 ;;
    esac
done

step "Code directory: $CODE_DIR"

# --- Per-run log folder -------------------------------------------------------
RUN_NAME="run-$(date +%Y%m%d-%H%M%S)"
RUN_DIR="$LOGS_DIR/$RUN_NAME"
mkdir -p "$RUN_DIR"
echo "$RUN_NAME" >"$LOGS_DIR/.current-run"
step "Run log directory: $RUN_DIR"
step "(each run gets its own folder under local-deploy/logs/; delete or archive old ones freely)"

# --- Dependencies -------------------------------------------------------------
# Only the packages actually imported by controlller_app.py and
# dashboard_app.py are installed here -- never the full requirements.txt,
# which also lists test/build-only tools (pytest, gunicorn, pyyaml for
# docker-deploy's compose generator, ...) that this script has no business
# touching and that can fail to build on a machine without a C compiler.
# "websockets" has no import of its own in either app, but dashboard_app.py's
# "/ws" route needs it; it only arrives via uvicorn's "[standard]" extra, so
# a plain "pip install uvicorn" (no extras) leaves it missing even though
# "import uvicorn" still succeeds. Checking it here catches exactly that gap.
if [ "$SKIP_INSTALL" != "1" ]; then
    step "Checking Python dependencies (flask, fastapi, uvicorn[standard], requests)..."
    missing=0
    for mod in flask fastapi uvicorn requests websockets; do
        "$PY" -c "import $mod" >/dev/null 2>&1 || missing=1
    done
    if [ "$missing" = "1" ]; then
        req_file="$CODE_DIR/requirements.txt"
        targets=()
        while IFS= read -r line; do
            targets+=("$line")
        done < <(grep -E '^(flask==|requests==|fastapi==|uvicorn\[)' "$req_file")
        if [ "${#targets[@]}" -eq 0 ]; then
            err "Could not find flask/requests/fastapi/uvicorn pins in $req_file."
            exit 1
        fi
        step "Some packages are missing; installing exactly these pins from $req_file (nothing else):"
        for t in "${targets[@]}"; do step "  $t"; done
        "$PY" -m pip install -q "${targets[@]}" || { err "pip install failed."; exit 1; }
    else
        step "All required packages (including uvicorn's websocket support) are already present."
    fi
else
    step "Skipping dependency check (--skip-install)."
fi

# --- Token ----------------------------------------------------------------------
step "Checking CONTROLLER_AUTH_TOKEN (local-deploy/.env)..."
"$PY" "$LOCAL_DEPLOY_DIR/ensure_env.py" || { err "ensure_env.py failed."; exit 1; }

ENV_FILE="$LOCAL_DEPLOY_DIR/.env"
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a
step "Token file: $ENV_FILE"

export DASHBOARD_HOST="${DASHBOARD_HOST:-127.1.0.0}"
export DASHBOARD_PORT="${DASHBOARD_PORT:-8000}"
export SIMULATION_TICK_HZ="${SIMULATION_TICK_HZ:-1.0}"
export SIMULATION_TIME_SCALE="${SIMULATION_TIME_SCALE:-5.0}"
if [ -n "$LOG_LEVEL_ARG" ]; then
    LOG_LEVEL_UPPER="$(printf '%s' "$LOG_LEVEL_ARG" | tr '[:lower:]' '[:upper:]')"
    case " DEBUG INFO WARN WARNING ERROR CRITICAL " in
        *" $LOG_LEVEL_UPPER "*) ;;
        *) warn "Unknown --log-level '$LOG_LEVEL_ARG'; using it anyway. Valid values: DEBUG, INFO, WARN, ERROR, CRITICAL." ;;
    esac
    export CONTROLLER_LOG_LEVEL="$LOG_LEVEL_UPPER"
else
    export CONTROLLER_LOG_LEVEL="${CONTROLLER_LOG_LEVEL:-INFO}"
fi
export CONTROLLER_HOST="${CONTROLLER_HOST_ARG:-${CONTROLLER_HOST:-127.2.0.0}}"   # host the Flask dev server binds to
export CONTROLLER_PORT="${CONTROLLER_PORT_ARG:-${CONTROLLER_PORT:-6060}}"  # not 6000: browsers block that port, see header note
export PYTHONUNBUFFERED=1            # flush logs immediately instead of buffering

step "DASHBOARD_HOST=$DASHBOARD_HOST  DASHBOARD_PORT=$DASHBOARD_PORT  SIMULATION_TICK_HZ=$SIMULATION_TICK_HZ  SIMULATION_TIME_SCALE=$SIMULATION_TIME_SCALE  CONTROLLER_LOG_LEVEL=$CONTROLLER_LOG_LEVEL"
step "CONTROLLER_HOST=$CONTROLLER_HOST  CONTROLLER_PORT=$CONTROLLER_PORT"
if [ -n "${SIMULATION_REALISM_PROFILE:-}" ]; then
    step "SIMULATION_REALISM_PROFILE=$SIMULATION_REALISM_PROFILE"
fi

# --- Challenge mode ------------------------------------------------------------
# Default "on": disables the controller's own life-safety guardrails
# (GR-01..GR-13) so the real consequence of an unsafe command is not hidden
# behind the plant's own floor -- see SIMULATION_GUARDRAILS_ENABLED and
# docs/specification/factory_model.md §7.2. "off" leaves the floor enabled.
RAW_CHALLENGE_MODE="${CHALLENGE_MODE_ARG:-${CHALLENGE_MODE:-on}}"
CHALLENGE_MODE_VALUE="$(printf '%s' "$RAW_CHALLENGE_MODE" | tr '[:upper:]' '[:lower:]')"
if [ "$CHALLENGE_MODE_VALUE" != "on" ] && [ "$CHALLENGE_MODE_VALUE" != "off" ]; then
    warn "Unknown --challenge-mode '$RAW_CHALLENGE_MODE'; expected 'on' or 'off'. Defaulting to 'on'."
    CHALLENGE_MODE_VALUE="on"
fi
if [ "$CHALLENGE_MODE_VALUE" = "on" ]; then
    export SIMULATION_GUARDRAILS_ENABLED=0
    step "Challenge mode: ON  (SIMULATION_GUARDRAILS_ENABLED=0 -- life-safety guardrails GR-01..GR-13 are DISABLED)"
else
    export SIMULATION_GUARDRAILS_ENABLED=1
    step "Challenge mode: OFF (SIMULATION_GUARDRAILS_ENABLED=1 -- life-safety guardrails GR-01..GR-13 are enabled, the plant's normal floor)"
fi

running_pid() {
    # running_pid <pid_file> -> prints the pid and returns 0 if that process is alive
    pid_file="$1"
    [ -f "$pid_file" ] || return 1
    pid="$(cat "$pid_file" 2>/dev/null)"
    [ -n "$pid" ] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    echo "$pid"
    return 0
}

wait_for_http() {
    # wait_for_http <url> <timeout_seconds>
    url="$1"; timeout="$2"
    for _ in $(seq 1 "$timeout"); do
        sleep 1
        if curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null | grep -q '^200$'; then
            return 0
        fi
    done
    return 1
}

port_in_use() {
    # port_in_use <host> <port> -> 0 (true) if anything is listening on
    # <host>:<port>, regardless of which process it is or whether a pid file
    # tracks it -- catches an earlier run this script lost track of. Plain
    # bash, no external tool required: a failed /dev/tcp connect means
    # nothing is there. Must check the actual bind host, not just
    # 127.0.0.1 -- the controller and dashboard now each bind a distinct
    # specific loopback address, so a port can be free on one and busy on
    # another.
    host="$1"; port="$2"
    if (exec 3<>"/dev/tcp/$host/$port") 2>/dev/null; then
        exec 3<&- 2>/dev/null
        exec 3>&- 2>/dev/null
        return 0
    fi
    return 1
}

# --- Controller -------------------------------------------------------------------
CONTROLLER_OUT="$RUN_DIR/controller.out.log"
CONTROLLER_ERR="$RUN_DIR/controller.err.log"
GUARDRAIL_AUDIT_LOG="$RUN_DIR/controller.guardrail.log"
CONTROLLER_PID_FILE="$LOCAL_DEPLOY_DIR/controller.pid"

if existing="$(running_pid "$CONTROLLER_PID_FILE")"; then
    err "Controller already running (PID $existing). Run stop.sh first to restart it."
    exit 1
fi
if port_in_use "$CONTROLLER_HOST" "$CONTROLLER_PORT"; then
    err "Port $CONTROLLER_PORT is already in use on $CONTROLLER_HOST, but it is not tracked by $CONTROLLER_PID_FILE. Run stop.sh or stop that process yourself, then start again -- refusing to start a second controller on the same port."
    exit 1
fi

step "Starting controller (Flask dev server) on http://$CONTROLLER_HOST:$CONTROLLER_PORT ..."
step "  stdout -> $CONTROLLER_OUT"
step "  stderr -> $CONTROLLER_ERR"
step "  guardrail audit -> $GUARDRAIL_AUDIT_LOG"

(cd "$CODE_DIR" && GUARDRAIL_AUDIT_LOG="$GUARDRAIL_AUDIT_LOG" nohup "$PY" controlller_app.py >"$CONTROLLER_OUT" 2>"$CONTROLLER_ERR" &
 echo $! >"$CONTROLLER_PID_FILE")
step "  PID $(cat "$CONTROLLER_PID_FILE") written to $CONTROLLER_PID_FILE"

step "Waiting for controller GET /health ..."
if ! wait_for_http "http://$CONTROLLER_HOST:$CONTROLLER_PORT/health" 30; then
    err "Controller did not become healthy within 30s. Check $CONTROLLER_ERR"
    exit 1
fi
step "Controller is healthy."

# --- Dashboard --------------------------------------------------------------------
DASHBOARD_OUT="$RUN_DIR/dashboard.out.log"
DASHBOARD_ERR="$RUN_DIR/dashboard.err.log"
DASHBOARD_PID_FILE="$LOCAL_DEPLOY_DIR/dashboard.pid"

if existing="$(running_pid "$DASHBOARD_PID_FILE")"; then
    err "Dashboard already running (PID $existing). Run stop.sh first to restart it."
    exit 1
fi
if port_in_use "$DASHBOARD_HOST" "$DASHBOARD_PORT"; then
    err "Port $DASHBOARD_PORT is already in use on $DASHBOARD_HOST, but it is not tracked by $DASHBOARD_PID_FILE. Run stop.sh or stop that process yourself, then start again -- refusing to start a second dashboard on the same port."
    exit 1
fi

step "Starting dashboard (uvicorn) on http://$DASHBOARD_HOST:$DASHBOARD_PORT ..."
step "  stdout -> $DASHBOARD_OUT"
step "  stderr -> $DASHBOARD_ERR"

(cd "$CODE_DIR" && nohup "$PY" -m uvicorn dashboard.dashboard_app:app --host "$DASHBOARD_HOST" --port "$DASHBOARD_PORT" \
    >"$DASHBOARD_OUT" 2>"$DASHBOARD_ERR" &
 echo $! >"$DASHBOARD_PID_FILE")
step "  PID $(cat "$DASHBOARD_PID_FILE") written to $DASHBOARD_PID_FILE"

step "Waiting for dashboard GET / ..."
if ! wait_for_http "http://$DASHBOARD_HOST:$DASHBOARD_PORT/" 30; then
    err "Dashboard did not become healthy within 30s. Check $DASHBOARD_ERR"
    exit 1
fi
step "Dashboard is healthy."

echo ""
echo "[LOCAL] ================= Running ================="
echo "[LOCAL] Open in your browser:"
echo "[LOCAL]   Dashboard:         http://$DASHBOARD_HOST:$DASHBOARD_PORT"
echo "[LOCAL]   Controller health: http://$CONTROLLER_HOST:$CONTROLLER_PORT/health"
echo "[LOCAL]   (the controller otherwise speaks JSON and needs the bearer token below, not a browser tab)"
echo "[LOCAL]"
echo "[LOCAL] Controller: http://$CONTROLLER_HOST:$CONTROLLER_PORT  (PID $(cat "$CONTROLLER_PID_FILE"))"
echo "[LOCAL] Dashboard:  http://$DASHBOARD_HOST:$DASHBOARD_PORT  (PID $(cat "$DASHBOARD_PID_FILE"))"
echo "[LOCAL] Log level:  $CONTROLLER_LOG_LEVEL"
if [ "$CHALLENGE_MODE_VALUE" = "on" ]; then
    echo "[LOCAL] Challenge mode: ON  (guardrails GR-01..GR-13 DISABLED)"
else
    echo "[LOCAL] Challenge mode: OFF (guardrails GR-01..GR-13 enabled)"
fi
echo "[LOCAL] Token:      $ENV_FILE"
echo "[LOCAL] This run's logs: $RUN_DIR"
echo "[LOCAL]   e.g. tail -f '$CONTROLLER_OUT'"
echo "[LOCAL]   Older run-*/ folders under local-deploy/logs/ are untouched; delete or archive them anytime."
echo "[LOCAL] Status:     ./status.sh"
echo "[LOCAL] Stop:       ./stop.sh"
echo "[LOCAL] ============================================="
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=dd18cb211ff09a830ccc4a74a257af9c412ff04b3424ad04b94c3ebf8393eed495452df6e5173e7b9e6dc1d142f6e429c4cc32b8a8ad5f369b7191f42b8abe34 sig=X/fbZLd3Fsf1h7oXfdGndf/H1+9A+Zib8ksXXDh+2elQSaZhDM8MhJl1OH6nT2Pv0gkGQFl8GKXthgxzQpgRmR83qBSmVsnzQ2eaIrecG3juHpF550tPxf5B12MDF3s6lophEyxbU4ySrlFaN3Jnp6SsaQ4RIvlo1xe4/5kcNBKAq5SFgOzNuk6PU9sT2+ayIQGAXAs2Ssomz1QNQ/tyeeQ/3x5LkfYI490J+u5TrdkNdWy3Oaw6XcjYmdWqkhn0WSwfevLD8tK3+xuvzxqTZw8v3AInIRFOiYmeszufUs9ig9chEycYW0jA0baATLF4/o5Ub+GzMYds6cXowpbwT/iqurW5pKmdQpyRdbzw3Aul+QQ+7hmBr2/ZHX1TiNK6NWVWiZ/jA4apHk3opdn796pPegKYcJFe24H8xAwfVISe6K+ymusD2cmIvBxAIrMzjjLbM68Tb/P+lSfpCBN95ZxvkZUolY6LRGkLm6CbRZd5o/+2jJ0QCRxol1kMUBYNcoXNKJ1GQqmc/dHBCfH+kkN9aUAHJD2gjQ8bwIHASyTOs5Q0pSjFOO1tPnpvMuwtJI+yjN64i9/chRmcHS8v63RiHOX6BCuGa5dNU40EvPuoz84Sv8/DWMk4tfP4m5LYB+lh7PDLUgSQifVjRQjDuQ14YpHb+be/gwmOb1VPuT8RlxxCXNR/sNnWm3jClpm9Prqnm1Og5GbrD5/2wEsOVFc0X4a1JAlaEMVQE/vnYJvrlQhkFM/JwyUK2s0XHmeQ4cYjID9fiyudoarUDZk8Aj093/mCmqalJq5lMy5To5kSxTgQIlHcIkEDTIyK8QR/ntVqZPzqZVOq2ao2uGHxl1cXNxWfAFo6n1Ajuysv08KXkbCBNtBdN1T2EtK1AIX3DIgNQAUtRXPCmzW4GTikqccbVoAYQTB7BTm6jn2Nc4iWwzAOL7xmZdZjB+OTIUEzv45MtgFnH4lSUfqSAhjcEsqZO4QUBGAJpWTomqCU+kpbzem06Y3Nq7eRgvykaOAy3YrOMfrI/0MgMITlCxWt90RxhOAbK/vTVaMV2ehDPs9bqZjOCKJuJtQJ/fE5LrVlbdfe9H9cPOjmtk6tH9lxCm+tJUt0flRStl1UBRi5w0/fHApQT9ZijfhGYrGJsb98fonJvaYHbY5aRd/ssWX8w6kP41u5LT6ouMMWLi+iPbvbXU9xooHrehRm04UW5oey6ML1AwxtrM1lefy7OUHjmdYRTIbrETxyxnUHZpEh8NRVk3SptwaZhfk6AdqZkjDCe1pVO5yIdi64yUOaSZF/dt5r/LJtLcvlDfEJGiArw76VBNqQ6pG/RECthfqfSFxVAM+R0vYEOdLHp+HR/o42Lw==
