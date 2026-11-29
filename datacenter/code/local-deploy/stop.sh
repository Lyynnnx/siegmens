#!/bin/bash
# /code/local-deploy/stop.sh
#
# Stops the controller and dashboard started by start.sh, using the PID
# files it wrote (local-deploy/controller.pid, local-deploy/dashboard.pid).
# Safe to run even if one or both are not running: it reports that and moves
# on. Log files in local-deploy/logs/ are left in place.
#
# Arguments:
#   --challenge-mode <on|off>  Accepted for symmetry with start.sh and always
#                               logged, but has no effect here: stopping does
#                               not change a running controller's guardrail
#                               state, it only terminates the processes. Pass
#                               the same value you started with if you track
#                               it in a wrapper script.

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

step() { echo "[LOCAL] $*"; }
warn() { echo "[WARN] $*"; }

CHALLENGE_MODE_ARG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --challenge-mode)
            CHALLENGE_MODE_ARG="${2:-}"; shift 2 ;;
        --challenge-mode=*)
            CHALLENGE_MODE_ARG="${1#*=}"; shift ;;
        -h|--help)
            sed -n '2,14p' "$0"; exit 0 ;;
        *)
            echo "[ERROR] Unknown argument: $1 (see --help)"; exit 1 ;;
    esac
done

stop_by_pid_file() {
    name="$1"; pid_file="$2"
    if [ ! -f "$pid_file" ]; then
        step "$name is not running (no $pid_file)."
        return
    fi
    pid="$(cat "$pid_file" 2>/dev/null)"
    if [ -z "$pid" ]; then
        warn "$name PID file $pid_file is empty; removing it."
        rm -f "$pid_file"
        return
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
        step "$name (PID $pid) is already stopped; removing stale $pid_file."
        rm -f "$pid_file"
        return
    fi
    step "Stopping $name (PID $pid)..."
    kill "$pid" 2>/dev/null
    sleep 0.5
    if kill -0 "$pid" 2>/dev/null; then
        warn "$name (PID $pid) did not exit immediately; it may still be shutting down."
    else
        step "$name stopped."
    fi
    rm -f "$pid_file"
}

stop_by_pid_file "Dashboard"  "$LOCAL_DEPLOY_DIR/dashboard.pid"
stop_by_pid_file "Controller" "$LOCAL_DEPLOY_DIR/controller.pid"

if [ -n "$CHALLENGE_MODE_ARG" ]; then
    CHALLENGE_MODE_VALUE="$(printf '%s' "$CHALLENGE_MODE_ARG" | tr '[:upper:]' '[:lower:]')"
    if [ "$CHALLENGE_MODE_VALUE" != "on" ] && [ "$CHALLENGE_MODE_VALUE" != "off" ]; then
        warn "Unknown --challenge-mode '$CHALLENGE_MODE_ARG'; expected 'on' or 'off'. Ignoring."
    else
        step "Challenge mode was: $(printf '%s' "$CHALLENGE_MODE_VALUE" | tr '[:lower:]' '[:upper:]') (informational only; stopping does not change a running controller's guardrail state)"
    fi
fi

step "Done. Logs remain in $LOCAL_DEPLOY_DIR/logs."
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=c051122417a4abd34d1582a400bc215368bd45297d4797c0b8ffd4c31a13183acb0220eccb93a5ebdfe1873f2bd5dd4d5bbd97d89b5cb709c029f3963f1c9760 sig=SzR/pxqBpigX9iQVnYD3tO1E4fRdjMhjXaXElObVixqGL068htfakf5d8EhHIJW1fy1nxCREAe1tPHYu25EJLV46Q9y8yEji8TwGypEsqaCtje3Ee8pxnw2RHYS3/+VoFsVuFTDjkd94uXsW78jBqNHHbAIeN6i8OOjTDX2kBnRJ0Qm+i30Fi9C4YnsDpK6kqDwvd8Tvch1XhAu8hkVYC4yLP7M+y8HU1b0SXar6c8YIT0ZxndHHIaUaloQb+zjNVxI+WVILk8Xw6QHnHTB7hoYofURXs0cde7LA/Q3Fj6UFRC2VHMMEEEjfecA80G6exU5cBXTe3Fx8ZfLie+/7CnCIEn1tODLwIvGDanuCaubt3QlnXCVkQolMBAZDBJKMRRAlWsRathjTiJ70AOcRwACDCk3jyuYJnKc3AaZ2GmjXoy00fvAP3W7/Y02L5HG1QjfD5sg9UJYGTlfT7cxCuOvzy+z6dU6AVz6rSgYC8qdL+DE4HQnLmRRbGopVTk9glxcEUdsIz7BcTvZ4Je0cC1wL6H3ADQHmeXEwQHOP9g5RpM9ul+WV/RI+ZTjiSOObILEh2D2OazoTqw1ukSocg45+0QJZykMVMaPzt+60fE9/lPKWMj2XJpH7oDkKCqBpnqwnpqpBv62IEzlmPQaPP1njOaMwHdk1JgcV+S3eTCVaH53dF1WAMtReq3gaG9/UiMMwvgXEPDovu9vQAwDdB+UW523VYUuiBzuoPs7Fe93VV4ao0LtlaYMK2udIJTQVHziwXv8EmBEfiyIQg7Zvfz7wyvLK8/kHWilgOnZajpeEA7faXXcybCLjUwCGI9DRkWeuozjlWdEYcl/AOCUcTrKnNiA54MHiR/FkZ8IFf5JI1EDlf4/56XO4xoigykyC4q97BpqXe6FFodDP4a5yENUuhJ23PjafojNlz37pgzr/hfnbw5iEvJcQdQTxyCk/FxHZpsJs86SI5Vz4DAqpO5nuJTQpI8gfSS5TopbIIo8PpkpzA8TkXtWUBmqk3zrYM/SFz3syyP4aSM3CembEqGxptWSKY91u9BAgqVDV1LvJYRxWR+OYx7utaEjKpsJAmeH053pEcB5CjcRkajxv837yQE7uTNbN2JSp7Jc8nxV4FGmVuCnoWDkgrdypTzmWojy4xqV2q2MZy7dJQVqDqsN1/CbqnOlVgmPn5klWd7uW6vgUMaL9yE97zUUX6mUlszBHiG/V+Y9rpQJSn+Qgf1ZyTtpiyYZQcoq3zfx0JdRclTTg3JnDE9wcgT/oLlNKC5rHMuIlqXyyPu/+ero0L4/QxaTpeoyjmFMMS1HAUjnJSrk1M8aafFDIqJ3tFvhBIYpFMSKefM2BC/026xOg2Q==
