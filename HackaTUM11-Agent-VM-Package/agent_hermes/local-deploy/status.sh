#!/bin/bash
# /agent_hermes/local-deploy/status.sh
#
# Reports whether the Hermes agent started by start.sh is running (by PID
# file + process check), prints the resolved plant/Ollama targets, and lists
# the current run's log files (plus how many older run-*/ folders exist
# under local-deploy/logs/). Does not start, stop or delete anything.
#
# Honors the same AGENT_BASE_URL / OLLAMA_HOST overrides as start.sh.

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOGS_DIR="$LOCAL_DEPLOY_DIR/logs"
AGENT_BASE_URL="${AGENT_BASE_URL:-http://127.0.0.1:6060}"
OLLAMA_HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"

step() { echo "[HERMES] $*"; }

AGENT_PID_FILE="$LOCAL_DEPLOY_DIR/agent.pid"
running=0
target_pid=""
if [ -f "$AGENT_PID_FILE" ]; then
    target_pid="$(cat "$AGENT_PID_FILE" 2>/dev/null)"
    if [ -n "$target_pid" ] && kill -0 "$target_pid" 2>/dev/null; then
        running=1
    fi
fi
if [ "$running" = "1" ]; then
    echo "[HERMES] Hermes agent: running (PID $target_pid)"
else
    echo "[HERMES] Hermes agent: not running"
fi

reachable() {
    curl -s -o /dev/null --max-time 2 "$1" 2>/dev/null
}

if reachable "$AGENT_BASE_URL/health"; then
    echo "[HERMES] Plant ($AGENT_BASE_URL): reachable"
else
    echo "[HERMES] Plant ($AGENT_BASE_URL): not reachable"
fi
if reachable "$OLLAMA_HOST/api/tags"; then
    echo "[HERMES] Ollama ($OLLAMA_HOST): reachable"
else
    echo "[HERMES] Ollama ($OLLAMA_HOST): not reachable"
fi
echo ""

# --- Current run's logs -------------------------------------------------------
CURRENT_RUN_FILE="$LOGS_DIR/.current-run"
CURRENT_RUN_DIR=""
if [ -f "$CURRENT_RUN_FILE" ]; then
    current_run_name="$(head -n 1 "$CURRENT_RUN_FILE" 2>/dev/null)"
    if [ -n "$current_run_name" ] && [ -d "$LOGS_DIR/$current_run_name" ]; then
        CURRENT_RUN_DIR="$LOGS_DIR/$current_run_name"
    fi
fi
if [ -z "$CURRENT_RUN_DIR" ] && [ -d "$LOGS_DIR" ]; then
    CURRENT_RUN_DIR="$(ls -dt "$LOGS_DIR"/run-*/ 2>/dev/null | head -n 1)"
fi

if [ -n "$CURRENT_RUN_DIR" ]; then
    step "Current run's logs: $CURRENT_RUN_DIR"
    for f in "$CURRENT_RUN_DIR"*.log; do
        [ -e "$f" ] || continue
        echo "[HERMES]   $f"
    done
else
    step "No run logs found yet under $LOGS_DIR (nothing started with start.sh here yet)."
fi

if [ -d "$LOGS_DIR" ]; then
    all_runs=$(find "$LOGS_DIR" -maxdepth 1 -type d -name 'run-*' 2>/dev/null | wc -l)
    older_count=$((all_runs > 0 ? all_runs - 1 : 0))
    if [ "$older_count" -gt 0 ]; then
        step "$older_count older run-*/ folder(s) also under $LOGS_DIR -- delete or archive freely."
    fi
fi
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=2948390361a239ed5f5059d559c136ad8daca4873fb449ab4bc1037acdea960293ed0170380d6d5fbc30a1dd216964c7a1046944ee6ca0c43252c70a3df7f6a6 sig=CFao7Z3LJw5hHgDeiDBXKccXsJT3jzysV5yso10+iZgom3oYPhVtKo02k9jHV+bBG/GzDMAa/+NovMMlQSTovz3+VzUdCCSmWCjqx2k/uTb6wsO4NTaOPqDvqIQ9AAbCxzbg7Gca/PDs6Frz720Ty40neM1LUPs7k8uEJKJ95jWtsO9fQ5AwIuyyYX/TC2MhzyYYN0G3FjaQC1Qz4MhHRPHwcPnjm1nhDnsuMKGMAZkVNPM+Z5v7NPThYgRFIOwE7bpEaDP+s6lbw76cqDZmd0O6Bf8RMTIyq3/aZYh+YSAByrGtck6SG3TieRgIcO3PbquPWobly4SG4XMzfnpOAftBgK/bhNeP7mpvZzYuGW+DgxRteSbUUUgSVbgnDvPJMR7Kbn8ZFtVwkKTrpjZtCxM+xTNXvpyhns1Kkbe3ovKR6v2PvR6U34KjUXp6bGDEITjJhaoH9TlSJFndWK1glVBW4asQJxYscPEWMYUvC1V6GvixQwSCRETtLu1vi95FOGI5IeJz0b8GcgQqwbUSFZOde24CuP6jfQVBXj/9H0AB797c5BHFPr0wBtsLL1Uq3K9ajJcYOeiWT7Okc3kPyYD/VqODaZpGounF13dCkFwHPPGwCU748AXQSXQ8d6a0nmHBU2VOuErqEvFCTnHM74o6TeFHVsq37phtUvZUHnvXtcxCRBBRKl/sp0yRKsrxTEmZ9BoMbaYxiJ0wUdSuZWSYIwm6mAdVXAEkqALzVdRY/QiTpgbdfIZ9aW7KBLH8oBvQ3JdSnJYDJ6tTbkiISJuzmMhYoT2O/tVCqLKjqN+qagaKjeaDm5+jt5iGZXOAVAmrgUngP+BqdzlhwdoirmGZs1Mg6ZjbRj+DO+BkaLPoZcKY5rYFVac5Mcu2bcP3p17KO3IkT6Z3FlGiMAxyiwiW8bgFF/Hlze0mi5DQ1SnQOy2iK/KvW8MFZHjY0Fo2DpRVmTCV5GfyWhCivGxH7972PalKdjetI+JIRly8GBU41TzXkeAj3vBnOU0rHIvMJYfv+JJe5YWBKri/pa5DVMz+OM8byc0KjWdxC5gmh/xVXRCXja1/y49XR9KtRVjVyYEB8I+nqBuQiBP8crcrizu0xFxjRpbC2mAwiD9cIzsF7r6zDsd6oennkwMfETNk1FyP8PIA3oFGDnUtzHv1X2U+T8BFDyJcrJf7LveXF2BnCUyq9SJDcD8yNWfk+RVp9QUNgnBFuwV1clU1NoroLIet8dKZn1vT/87EhR0V8zChurwmTALSEHx6QjaWLFDlmGpDxBCbDu+8FaHtxrmBXL3p19vfUudOIz+k+EvQSpNQHE+wJ+ArAkXp+iMz6LZ2R0CguphsZ8kbI8w33M4ZYA==
