#!/bin/bash
# /agent_hermes/local-deploy/stop.sh
#
# Stops the Hermes agent started by start.sh, using the PID file it wrote
# (local-deploy/agent.pid). Safe to run even if it is not running: it
# reports that and moves on. Log files in local-deploy/logs/ are left in
# place. (--once runs leave no PID file, since they never backgrounded.)

set -u

LOCAL_DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

step() { echo "[HERMES] $*"; }
warn() { echo "[WARN] $*"; }

AGENT_PID_FILE="$LOCAL_DEPLOY_DIR/agent.pid"

if [ ! -f "$AGENT_PID_FILE" ]; then
    step "Hermes agent is not running (no $AGENT_PID_FILE)."
    exit 0
fi
pid="$(cat "$AGENT_PID_FILE" 2>/dev/null)"
if [ -z "$pid" ]; then
    warn "Agent PID file $AGENT_PID_FILE is empty; removing it."
    rm -f "$AGENT_PID_FILE"
    exit 0
fi
if ! kill -0 "$pid" 2>/dev/null; then
    step "Hermes agent (PID $pid) is already stopped; removing stale $AGENT_PID_FILE."
    rm -f "$AGENT_PID_FILE"
    exit 0
fi
step "Stopping Hermes agent (PID $pid)..."
kill "$pid" 2>/dev/null
sleep 0.5
if kill -0 "$pid" 2>/dev/null; then
    warn "Hermes agent (PID $pid) did not exit immediately; it may still be shutting down."
else
    step "Hermes agent stopped."
fi
rm -f "$AGENT_PID_FILE"

step "Done. Logs remain in $LOCAL_DEPLOY_DIR/logs."
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=82e19e8eeae40898e401cbff969b9b4106a229e3036b2fcd8ccf6edeb00683f21f7c935456e93602b16cf3b44015eb43a2cbe63e08317f3d21ae83bebf0975b3 sig=WiQr7tddIN0af7lKWNwMlBIPbS2QGrwgwdhPd6zH1vMSJv0ZkZIr+UfeRzdMpOaXLAYosUxnX/qaT2miqFavmv/zED2Mon1y7cDSeRPNKWxoJA9qX1Y5eIlIpTseQOyomRcK9SJph5vWHALwdYkcicJAC9SccrMNmQU511duifiRf9P2x1H2HZWAaHmJBG1r9Nt3TPxKylO163JuL0rwvtUZGh+e28RvcQpVgNJCajKU2rlBrBcvFXYPvsc7dQyugEdA89O7Loc7d9k/t0Wuh2F9VswbwRVIXkPkAHmlu3//j5Ps1CdI7qsRcrILPmp5NqxU2I1cRBmCnNrEQWP9Oj9L8yDISEo6EqCz2EIrCj5eglZHtYty5Pb1/wKg629/o70zWDOw9P5YEadQaHknBB08lZz/8m0zPmHiMC9b9x8cOS2FI1cuJ/95aPie46Z2N9nsIUq5mC71fNA9+mfeESnxbjjaTk5pk5wudk8BX+tj4BqDha9Sa1fM6/sWGC63lSaNGo5VoBxIGZAnO/hWppeQR1nDjdUyPaRu68p2EAIi2/NLyGfgUqx7s3s4c6FtHl0Ax7n57ueWnPVw20BMoAY61OzecoNe1PFH0skZ20zn+gKW1L0orji2nq5r0VYSW/sRLt2xtgewXBIwq9mceNK4c13+Tgpb7oH2rbHPkgR7fSL0L5Zef8/Lw+z1yzdcBx/4U/VG7NcClI6u1hlBdYUJO2Ln2eAMSmRGEfU2Ecg+WElIQEofTD9kdUN2NgNh+0ZNxDwVUa+zn/8yw9U0yoWmuelKI/cxF/8JH8Zk6I4VqoQWAzsVjHPNMGKPCtvKFl1j4vDXjnZcdc2Ik3K7G+5/hDVAwhD/O9KrpcvEm0FGeWzi3ZeCWRhHSc4q7oIbkOcrxumNqsuc303czOjuD26bqGSavbC3grVjYjnCpb1AbsCZVavDuOIv2OmiUdtoblKKW9IJuqAuFYbBXaQex3U3z3wvjpm9l0W7kU8X4oKwaAkBVj5ZsuOHAVW71Uu8Cnss3SFVrF/m/lZTW6begPz1FcqnmcG8es38fG4SJlmSjfXW2Pi7RhBWYvwoQ2dWeQ1ikIpPhzgSn+1NHK8i+LOtqCPItLzTcrWHlvnbxyWd7TF0nQfnsxyZ343uC3G3ocxG8XXOLdbBZ0+1QmcPjYro7ePlM/fLW6R6OXLSKLgriLrpJjQELtPR367UnqEvMMr4DhFItap79US/VnYxYmplGvLKpzOl5dN7GLv7l3DnVfxYEUTEVFW9coQTPMHYLatJmRQUcgIckZsaD1lfoNu8W0ca/M4jM+QlQvgt2u78nBV4sw4y6tsl/mx8kqAtgTBU65GAfhgAhprs0pgSDw==
