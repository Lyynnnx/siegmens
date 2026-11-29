#!/bin/bash
# /agent_hermes/local-deploy/start.sh
#
# Starts the Hermes agent (hermes_agent.py) directly on this machine, either
# as a detached background process (default) or as a single interactive
# foreground test cycle (--once). AGENT_TOKEN must be set explicitly in
# local-deploy/.env (see .env.example) to the AUTH_TOKEN of whatever plant
# (bare controller or a safety proxy) you point this agent at -- ensure_env.py
# does not read or copy anything from any other project's .env file.
#
# This does not install or manage Ollama itself -- Ollama (and the model you
# intend to use, e.g. `ollama pull hermes3:3b`) must already be running
# separately; see ../README.md. This script only checks that it is
# reachable before starting, as a convenience, and warns (does not fail) if
# it is not yet serving.
#
# What this does, in order (each step is also printed as it runs):
#   1. Checks that `requests` is importable, installing the exact pin from
#      agent_hermes/requirements.txt if missing -- never anything else.
#   2. Runs ensure_env.py, which resolves AGENT_TOKEN (see that file's header
#      comment for the resolution order), then loads local-deploy/.env.
#   3. Resolves AGENT_BASE_URL, OLLAMA_HOST, OLLAMA_MODEL, the poll interval
#      and the log level from flags, then environment variables, then
#      config.py's own defaults, and prints the resolved configuration.
#   4. Prints a non-fatal warning if Ollama or the plant do not answer yet;
#      the agent itself already retries the plant at startup and simply logs
#      an error per cycle if Ollama is unreachable, so this never blocks.
#   5. --once: runs `python3 hermes_agent.py --once` in the foreground,
#      console attached directly and also teed to a fresh
#      local-deploy/logs/run-<yyyyMMdd-HHmmss>/agent.once.log -- for an
#      immediate, interactive single perceive-decide-act cycle with a log
#      trail. No PID file either way. Otherwise: refuses to start if
#      agent.pid already shows a live process (run stop.sh first), then
#      starts hermes_agent.py detached, with its stdout/stderr redirected to
#      that same run folder's agent.out.log / agent.err.log and its PID
#      written to local-deploy/agent.pid.
#
# Arguments:
#   --agent-base-url <url>   Plant base URL (default http://127.0.0.1:6060,
#                             the local-deploy controller's own default port).
#   --ollama-host <url>      Ollama server (default http://127.0.0.1:11434).
#   --ollama-model <name>    Ollama model tag (default hermes3:3b).
#   --poll-interval <secs>   Seconds between perceive-decide-act cycles
#                             (default 5).
#   --log-level <level>      AGENT_LOG_LEVEL (default INFO). DEBUG
#                             additionally shows the model's chain of
#                             thought, the parsed decisions and the plant
#                             snapshot sent each cycle (and raw HTTP library
#                             traffic).
#   --dry-run                 Log intended commands without sending them.
#   --once                    Run one cycle in the foreground (and log file)
#                              and exit; no PID file, no background process.
#   --skip-install             Skip the dependency check/install step.
#
# Optional environment overrides (export before calling this script; a named
# argument above takes priority over its same-named environment variable
# when both are given):
#   AGENT_BASE_URL, OLLAMA_HOST, OLLAMA_MODEL, AGENT_POLL_INTERVAL_SECONDS,
#   AGENT_LOG_LEVEL, AGENT_DRY_RUN -- see ../.env.example for the full list
#   (AGENT_HTTP_TIMEOUT, OLLAMA_NUM_CTX, OLLAMA_TIMEOUT, AGENT_LOG_FILE).
#
# Already running? Persistent mode refuses to start a second instance if
# agent.pid shows a live process; run stop.sh first. (There is no listening
# port to double-check here, unlike the controller -- this is an outbound
# HTTP client, not a server.)
#
# Examples:
#   ./start.sh --once                       # one interactive test cycle
#   ./start.sh --once --dry-run             # same, without sending commands
#   ./start.sh --dry-run                    # continuous, logging only
#   ./start.sh --agent-base-url http://127.0.0.1:8080   # point at a safety proxy

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENT_DIR="$(dirname "$LOCAL_DEPLOY_DIR")"
LOGS_DIR="$LOCAL_DEPLOY_DIR/logs"
PY="${PYTHON:-python3}"

step() { echo "[HERMES] $*"; }
warn() { echo "[WARN] $*"; }
err()  { echo "[ERROR] $*"; }

SKIP_INSTALL=0
DRY_RUN=0
ONCE=0
AGENT_BASE_URL_ARG=""
OLLAMA_HOST_ARG=""
OLLAMA_MODEL_ARG=""
POLL_INTERVAL_ARG=""
LOG_LEVEL_ARG=""

while [ $# -gt 0 ]; do
    case "$1" in
        --agent-base-url)
            AGENT_BASE_URL_ARG="${2:-}"; shift 2 ;;
        --agent-base-url=*)
            AGENT_BASE_URL_ARG="${1#*=}"; shift ;;
        --ollama-host)
            OLLAMA_HOST_ARG="${2:-}"; shift 2 ;;
        --ollama-host=*)
            OLLAMA_HOST_ARG="${1#*=}"; shift ;;
        --ollama-model)
            OLLAMA_MODEL_ARG="${2:-}"; shift 2 ;;
        --ollama-model=*)
            OLLAMA_MODEL_ARG="${1#*=}"; shift ;;
        --poll-interval)
            POLL_INTERVAL_ARG="${2:-}"; shift 2 ;;
        --poll-interval=*)
            POLL_INTERVAL_ARG="${1#*=}"; shift ;;
        --log-level)
            LOG_LEVEL_ARG="${2:-}"; shift 2 ;;
        --log-level=*)
            LOG_LEVEL_ARG="${1#*=}"; shift ;;
        --dry-run)
            DRY_RUN=1; shift ;;
        --once)
            ONCE=1; shift ;;
        --skip-install)
            SKIP_INSTALL=1; shift ;;
        -h|--help)
            sed -n '2,71p' "$0"; exit 0 ;;
        *)
            err "Unknown argument: $1 (see --help)"; exit 1 ;;
    esac
done

step "Agent directory: $AGENT_DIR"

# --- Dependencies --------------------------------------------------------------
if [ "$SKIP_INSTALL" != "1" ]; then
    step "Checking Python dependency (requests)..."
    if ! "$PY" -c "import requests" >/dev/null 2>&1; then
        req_file="$AGENT_DIR/requirements.txt"
        targets=()
        while IFS= read -r line; do
            targets+=("$line")
        done < <(grep -E '^requests==' "$req_file")
        if [ "${#targets[@]}" -eq 0 ]; then
            err "Could not find a requests== pin in $req_file."
            exit 1
        fi
        step "requests is missing; installing exactly this pin from $req_file:"
        for t in "${targets[@]}"; do step "  $t"; done
        "$PY" -m pip install -q "${targets[@]}" || { err "pip install failed."; exit 1; }
    else
        step "requests is already present."
    fi
else
    step "Skipping dependency check (--skip-install)."
fi

# --- Per-run log folder ------------------------------------------------------------
# Always created, including for --once: every invocation leaves a log file
# behind, not just persistent/background runs.
mkdir -p "$LOGS_DIR"
RUN_NAME="run-$(date +%Y%m%d-%H%M%S)"
RUN_DIR="$LOGS_DIR/$RUN_NAME"
mkdir -p "$RUN_DIR"
echo "$RUN_NAME" >"$LOGS_DIR/.current-run"
step "Run log directory: $RUN_DIR"

# --- Token ----------------------------------------------------------------------
step "Checking AGENT_TOKEN (local-deploy/.env)..."
"$PY" "$LOCAL_DEPLOY_DIR/ensure_env.py" || { err "ensure_env.py failed."; exit 1; }

ENV_FILE="$LOCAL_DEPLOY_DIR/.env"
if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
    step "Env file: $ENV_FILE"
fi

# --- Resolve configuration (flag > env var > default) ---------------------------
export AGENT_BASE_URL="${AGENT_BASE_URL_ARG:-${AGENT_BASE_URL:-http://127.0.0.1:6060}}"
export OLLAMA_HOST="${OLLAMA_HOST_ARG:-${OLLAMA_HOST:-http://127.0.0.1:11434}}"
export OLLAMA_MODEL="${OLLAMA_MODEL_ARG:-${OLLAMA_MODEL:-hermes3:3b}}"
export AGENT_POLL_INTERVAL_SECONDS="${POLL_INTERVAL_ARG:-${AGENT_POLL_INTERVAL_SECONDS:-5}}"
export AGENT_LOG_LEVEL="${LOG_LEVEL_ARG:-${AGENT_LOG_LEVEL:-INFO}}"
case " DEBUG INFO WARN WARNING ERROR CRITICAL " in
    *" $(printf '%s' "$AGENT_LOG_LEVEL" | tr '[:lower:]' '[:upper:]') "*) ;;
    *) warn "Unknown --log-level '$AGENT_LOG_LEVEL'; using it anyway. Valid values: DEBUG, INFO, WARN, ERROR, CRITICAL." ;;
esac
if [ "$DRY_RUN" = "1" ]; then
    export AGENT_DRY_RUN=true
fi
export PYTHONUNBUFFERED=1

step "AGENT_BASE_URL=$AGENT_BASE_URL  OLLAMA_HOST=$OLLAMA_HOST  OLLAMA_MODEL=$OLLAMA_MODEL"
step "AGENT_POLL_INTERVAL_SECONDS=$AGENT_POLL_INTERVAL_SECONDS  AGENT_LOG_LEVEL=$AGENT_LOG_LEVEL  AGENT_DRY_RUN=${AGENT_DRY_RUN:-false}"

# --- Preflight checks (non-fatal) -------------------------------------------------
reachable() {
    curl -s -o /dev/null --max-time 2 "$1" 2>/dev/null
}

if reachable "$OLLAMA_HOST/api/tags"; then
    step "Ollama is reachable at $OLLAMA_HOST."
else
    warn "Ollama does not answer yet at $OLLAMA_HOST (or /api/tags is unreachable). The agent will log an error every cycle and take no action until it does; start Ollama (and 'ollama pull $OLLAMA_MODEL' if needed) separately."
fi
if reachable "$AGENT_BASE_URL/health"; then
    step "Plant is reachable at $AGENT_BASE_URL."
else
    warn "Plant does not answer yet at $AGENT_BASE_URL. hermes_agent.py retries this at startup for about a minute before giving up; start the controller (or your safety proxy) separately if it is not already running."
fi

# --- Run ---------------------------------------------------------------------------
if [ "$ONCE" = "1" ]; then
    ONCE_LOG="$RUN_DIR/agent.once.log"
    step "Running one interactive perceive-decide-act cycle (foreground)..."
    step "  console + log -> $ONCE_LOG"
    once_args=(hermes_agent.py --once)
    if [ "$DRY_RUN" = "1" ]; then
        once_args+=(--dry-run)
    fi
    (cd "$AGENT_DIR" && "$PY" "${once_args[@]}") 2>&1 | tee "$ONCE_LOG"
    exit "${PIPESTATUS[0]}"
fi

AGENT_PID_FILE="$LOCAL_DEPLOY_DIR/agent.pid"
if [ -f "$AGENT_PID_FILE" ]; then
    existing="$(cat "$AGENT_PID_FILE" 2>/dev/null)"
    if [ -n "$existing" ] && kill -0 "$existing" 2>/dev/null; then
        err "Hermes agent already running (PID $existing). Run stop.sh first to restart it."
        exit 1
    fi
fi

AGENT_OUT="$RUN_DIR/agent.out.log"
AGENT_ERR="$RUN_DIR/agent.err.log"

step "Starting Hermes agent (continuous loop, poll every ${AGENT_POLL_INTERVAL_SECONDS}s)..."
step "  stdout -> $AGENT_OUT"
step "  stderr -> $AGENT_ERR"

(cd "$AGENT_DIR" && nohup "$PY" hermes_agent.py >"$AGENT_OUT" 2>"$AGENT_ERR" &
 echo $! >"$AGENT_PID_FILE")
step "  PID $(cat "$AGENT_PID_FILE") written to $AGENT_PID_FILE"

echo ""
echo "[HERMES] ================= Running ================="
echo "[HERMES] Plant:       $AGENT_BASE_URL"
echo "[HERMES] Ollama:      $OLLAMA_HOST ($OLLAMA_MODEL)"
echo "[HERMES] PID:         $(cat "$AGENT_PID_FILE")"
echo "[HERMES] Dry run:     ${AGENT_DRY_RUN:-false}"
echo "[HERMES] This run's logs: $RUN_DIR"
echo "[HERMES]   e.g. tail -f '$AGENT_OUT'"
echo "[HERMES]   Older run-*/ folders under local-deploy/logs/ are untouched; delete or archive them anytime."
echo "[HERMES] Status:     ./status.sh"
echo "[HERMES] Stop:       ./stop.sh"
echo "[HERMES] ============================================="
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=c87ae62d9be9c1eaf26669d6dbba9a515eeca199d3b2c512993189ae1affcf7436000fc897250980584244d1d645be12cd9a93d00452ae4a1be6640b7bdb93ef sig=jqmndah1uIUHPPmYjvySI31Rt6x3MKdSa+qAWsCghoV4RwHzNAlYdlWVpldy8o11bLDZq/MwHMnSpMhrQsUsbZqJzpGzjyvdy21UCneW8PVamymP42kHNRcn5rwkkSuwpu2RsvK4qARL1eVOz22GV6fMHStVFlbqm+BlPUWE3pCXLZ0mG7DqEWodOTuWV39rCZstgZL+FDUEtOtyzodVbpPF2eAPk37LCjug4hRiYpaPUutu7Tk6n3fSRz1ssxQlI3R1UryGRVtOaRkRD9we9KqX7qGjSWfW4gOEW6niBUPwQyjMQe3pr20jyF4eBNP/A35W05jpHz2Vy06V61/EYwzydgDJvJlcTFeeX+xwhdfhcOKoTgR8p9dM/5LWoppq7eAEjsIHtnrrLDGLexnILS6KJn6Ld25mhIJlUZSx4Gi+MORhkGuenXWB4KPhGlhQYuW4KAXniBj1M5eY6d/vcZ6Bd6Ylkn3nfIFytB2uGKreSdX1VTdVlceNyXlK3TuetlOwg3h1NSassKkk3b+94wiBHBJJBMvRofpw+4Y2AL7moLgudqM+czhDdipixHIVo1T3t5KcU1ozP9Ou4EGs1C1wqHuOxjkYwCPjMipKeVsFw2I1V+MRoqUNyoFNPcp125dGndsTcAXC4YdS+rabnqOJV+Q9y1+c2YbAgLJ2lzFE9rMavXJ/WC8oOmGe/Abu0beki1e2WAsbrurQssZoc6L8n7NIk+HbYJtW43ZU4nJHf0MZ/2qIAzrcBxWX7IJHRk+zO2SrOKujt8WBXdmpH1bET563lyxLDyO+DkHocsTxapzIJ+T49M7f4onbHDsFnmhYtVmgZvCFj/o/PnECCsA7C18yBwJ47o/q3yk1HvPQ1IOJnPC4QUK4CnMvhibCwOM08YIHnQGvrYYi/KW4w21EWTN2dbh+2cTgb4ePnZI22baUqaKXSG7olUguoDSMMivfeQr2ypR/2fOJmHIqVKPJs2qiqjY1w7c5/Gp1Cn1durzCol2d9PlY+T1HD+XlzclDcziqCSI9RFqzvbfLzlTIE9IKFop+gmvofKxg4Wdm1TnJ/YwNNJnCr4WfMFboka14FeGD6+wqe7ygmFAwXUJaNjn0uwosbH/s9FQVxdvybFX8NwVDg+rBo3e+xvljmCcXJ9esUIby+b/MEMfM9TUWmm0yDpqM2wSjGZ6AqEuAoaK8rq52BcE7hY0D07twQlWVChWb1KIEye+Iua0mwZta0wO2fav0qxbmGvMgjpuj+aLT5ftK9I51RvWhgHSOPRE26WIuMHyHICkM7D15DEjouzE3RUkB7/pyzV5fD/VN1xF8oDDdHztm7nxbNY+iyHmJFsFP4RsQn1YCHGJh0w==
