#!/bin/bash
# /code/local-deploy/status.sh
#
# Reports whether the controller and dashboard started by start.sh are
# running (by PID file + process check) and reachable (by HTTP GET), prints
# the URLs to open, and lists the current run's log files (plus how many
# older run-*/ folders exist under local-deploy/logs/). Does not start, stop
# or delete anything.
#
# Honors the same CONTROLLER_HOST/CONTROLLER_PORT (default 127.2.0.0:6060) and
# DASHBOARD_HOST/DASHBOARD_PORT (default 127.1.0.0:8000) overrides as
# start.sh; see start.sh's header note on why the controller's local default
# port is 6060, not Docker's 6000.

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOGS_DIR="$LOCAL_DEPLOY_DIR/logs"
CONTROLLER_HOST="${CONTROLLER_HOST:-127.2.0.0}"
CONTROLLER_PORT="${CONTROLLER_PORT:-6060}"
DASHBOARD_HOST="${DASHBOARD_HOST:-127.1.0.0}"
DASHBOARD_PORT="${DASHBOARD_PORT:-8000}"

report() {
    name="$1"; pid_file="$2"; url="$3"
    process_state="not running"
    if [ -f "$pid_file" ]; then
        pid="$(cat "$pid_file" 2>/dev/null)"
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            process_state="running (PID $pid)"
        fi
    fi
    http_state="not reachable"
    if curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null | grep -q '^200$'; then
        http_state="reachable"
    fi
    echo "[LOCAL] $name : process $process_state, $url $http_state"
}

report "Controller" "$LOCAL_DEPLOY_DIR/controller.pid" "http://$CONTROLLER_HOST:$CONTROLLER_PORT/health"
report "Dashboard " "$LOCAL_DEPLOY_DIR/dashboard.pid"  "http://$DASHBOARD_HOST:$DASHBOARD_PORT/"

echo ""
echo "[LOCAL] Open in your browser:"
echo "[LOCAL]   Dashboard:         http://$DASHBOARD_HOST:$DASHBOARD_PORT"
echo "[LOCAL]   Controller health: http://$CONTROLLER_HOST:$CONTROLLER_PORT/health"
echo ""

# --- Current run's logs -------------------------------------------------------
CURRENT_RUN_DIR=""
if [ -f "$LOGS_DIR/.current-run" ]; then
    current_run_name="$(head -n 1 "$LOGS_DIR/.current-run" 2>/dev/null)"
    if [ -n "$current_run_name" ] && [ -d "$LOGS_DIR/$current_run_name" ]; then
        CURRENT_RUN_DIR="$LOGS_DIR/$current_run_name"
    fi
fi
if [ -z "$CURRENT_RUN_DIR" ] && [ -d "$LOGS_DIR" ]; then
    CURRENT_RUN_DIR="$(ls -1dt "$LOGS_DIR"/run-* 2>/dev/null | head -n 1)"
fi

if [ -n "$CURRENT_RUN_DIR" ] && [ -d "$CURRENT_RUN_DIR" ]; then
    echo "[LOCAL] Current run's logs: $CURRENT_RUN_DIR"
    for f in "$CURRENT_RUN_DIR"/*.log; do
        [ -e "$f" ] || continue
        size_kb=$(awk -v b="$(wc -c < "$f")" 'BEGIN{printf "%.1f", b/1024}')
        echo "[LOCAL]   $f  (${size_kb} KB)"
    done
else
    echo "[LOCAL] No run logs found yet under $LOGS_DIR (nothing started with start.sh here)."
fi

if [ -d "$LOGS_DIR" ]; then
    total_runs=$(ls -1d "$LOGS_DIR"/run-* 2>/dev/null | wc -l | tr -d ' ')
    older_runs=$(( total_runs > 0 ? total_runs - 1 : 0 ))
    if [ "$older_runs" -gt 0 ]; then
        echo "[LOCAL] $older_runs older run-*/ folder(s) also under $LOGS_DIR -- delete or archive freely."
    fi
fi
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=277044706c76e62a6e7a9ff6efbd74c17a74b4bdfa3ffae3253f044f1a9b3873daa928fafa1baa2566d5dddb6fea26d1810de8296b588231826026d9c623e275 sig=pQ75qGT1ciz/DH0N6YciptKfUCHZw4RNlZXDShsXQRv657stpD6kzElwD/bqswGTCgatyAHsm8SrehdhV5RowSK1nwrFe6gt2NW1+yOuL+OtlNTWdxAc5SkL7eX9pM5204Yt4kC0trAMSnW+z7PERYuvJnw6dQ2JozdWQkYdhX8V4lRlkdcNNlFHaqS2l2y2EHGkC1iqEMtR1l/SIZ2DkVnB+3dLBPBp5NskmBCYFRCMVPmQosMen1S9u4ULkJZlYPdcr+ZpnDf7iLn6xYdMYwb/48RVbawrra/5CL8cEuoDMAihB+eZVIoNlcNzd1f5/TAo6wgD0Tix9uFOfQfsLwCMGaXu4mNlqCbcAMLTP8GT3f4pc3viUPuHxoKku37LIGrZSvDYWstNwTroSYEuElbQ5Mskg9x9wVtSj20CJmybPJ0frX2PYUluSk3HUUsURKU79tTdxCb/m7G6yA3gd6JrEXMmsaSd76SAkxY1iuhElAjvVRk9MAf1wOJcgA+rsxVA9QAKFrmptF7sA7wZkB3hHi/wftVS8Eay/Svbp3NpwRpnFvkDs6jVh2JZJo2UAbh1sBtQYTf3IORttnG5n2Sl5RGxWVRX6MrP4aXdsG+PGb6CKEhCv8+vwDz4VMXlHNoADKk+IStFoMnZqNmv2D05O2X3sE6+GFWaswSSlkhM7ngh9n3RU5RyVgoA/pBmjAXX+OiD3rg+/JNuIGyzwlJJFHa9V5qeAs+bV6VU+uJFPRjYnhcOCpyt2f4q9lS62bZ/kf9p2x13SP+CRtE2PH3BQiicCt0VKF1AahaR8BBP5XlcEkF4xI5HJKumCUrKwHfwompGKSFM4Wl6J9HSfgD/Y1qbVQd4d1XmFDtnlRhow1VTZUZhgno80wJ1xbRLe+j9jvFVZYSnPaM4dd7AoX8gH8jk9/OKPXMtICxURdF4vDfzff3ECD4uDcyKDSrOkyZ81oIGQwF8wqE3BZg55MP8t1Gh0HZIDTmxC4FMkyGeqNb/OKVfARM4uoVrgWH6lnZgG1W8q56yjRB7amqlnQUVrpSDZUva84z7cPMWaCLaPdFTpkrXM4LoR4dg5Z44CKA3rB5Yzk0PLpR/Wiivq3I6OFQMSM43piksUq3Xa9yflXrlXw6+J8GGs5w5gPK72/vovhb0I+rz12h4DAcdoJprMQuySD/cRGL37j+IRn91mJqod73i21HXHDX/15mjVXXDdtH1aASAK9B+4pdkPzabRQfdZ8cPMTVvlXr1/T8aQBcMFacsoA2j49FX7daRGlednUrYxBYOzNXZyVWMzG4/271HoWZaIe1IFUzKUJbQfSkR+sQMEPh2qc4Mbu823PGSZZ76OOyRrehV2Gxb1w==
