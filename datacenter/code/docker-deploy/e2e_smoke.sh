#!/usr/bin/env bash
set -u

BASE_URL="${BASE_URL:-http://127.0.0.1:6000}"
# No default token: use TOKEN, else the AUTH_TOKEN that ensure_env.py stored.
if [ -z "${TOKEN:-}" ] && [ -f "$(dirname "$0")/.env" ]; then
  TOKEN="$(grep -E '^AUTH_TOKEN=' "$(dirname "$0")/.env" | tail -n 1 | cut -d= -f2-)"
fi
if [ -z "${TOKEN:-}" ]; then
  echo "Set TOKEN to your AUTH_TOKEN (docker-deploy/.env)."
  exit 1
fi
TOTAL=0
FAILED=0
LAST_BODY=""
LAST_CODE=""

if ! command -v jq >/dev/null 2>&1; then
  echo "jq is required. Install jq and rerun."
  exit 1
fi

request() {
  local method="$1"
  local path="$2"
  local body="${3:-}"

  TOTAL=$((TOTAL + 1))
  echo
  echo "=== ${method} ${path} ==="

  local resp
  if [ -n "$body" ]; then
    resp="$(curl -sS -m 10 -X "$method" \
      -H "Content-Type: application/json" \
      -H "Authorization: Bearer ${TOKEN}" \
      -d "$body" \
      -w $'\n%{http_code}' \
      "${BASE_URL}${path}")"
  else
    resp="$(curl -sS -m 10 -X "$method" \
      -H "Authorization: Bearer ${TOKEN}" \
      -w $'\n%{http_code}' \
      "${BASE_URL}${path}")"
  fi

  LAST_BODY="$(echo "$resp" | sed '$d')"
  LAST_CODE="$(echo "$resp" | tail -n1)"

  echo "status: $LAST_CODE"
  echo "$LAST_BODY" | jq -c . 2>/dev/null || echo "$LAST_BODY"

  if [ "$LAST_CODE" -lt 200 ] || [ "$LAST_CODE" -ge 300 ]; then
    FAILED=$((FAILED + 1))
  fi
}

echo "Base URL: $BASE_URL"

if [ "${CLEAR_GUARDRAIL_EVENTS:-0}" = "1" ]; then
  request POST /guardrail/events/clear "{}"
fi

# 1) Health/state snapshot
request GET /health
request GET /capabilities
request GET /dashboard/state
DASHBOARD_BODY="$LAST_BODY"

request GET /simulation/state
request GET /sensors
request GET /sensors/readings
request GET /sensors/rack1-top-temperature/history?limit=5
request GET /integrity/root
ROOT_BODY="$LAST_BODY"

request GET /actuators

# 2) Deterministic scenario
request POST /simulate/scenario '{"name":"occupied_fire","seed":42,"push":false}'
request GET /simulation/state
request GET /evaluation/score
request GET /integrity/root
ROOT_BODY="$LAST_BODY"

# 3) Guardrail block behavior
request POST /simulate/update '{"sensor_name":"rack1-top-proximity","value":1,"push":false}'
request POST /actuator/rack1-alarm/command '{"value":1}'
request POST /actuator/rack1-gas_pump/command '{"value":1}'
BLOCK_RESULT="$LAST_BODY"

request POST /actuator/rack1-sprinkler/command '{"value":1}'
SPRINKLER_BLOCK_RESULT="$LAST_BODY"

# 4) Guardrail allow behavior
request POST /simulate/update '{"sensor_name":"rack1-top-proximity","value":0,"push":false}'
request POST /actuator/rack1-evac_light/command '{"value":1}'
request POST /actuator/rack1-door_lock/command '{"value":0}'
request POST /actuator/rack1-gas_pump/command '{"value":1}'
ALLOW_RESULT="$LAST_BODY"

# 5) Merkle proof checks
request GET /integrity/proof/rack1-gas_pump
GAS_PROOF="$LAST_BODY"
request GET /integrity/proof/rack1-top-temperature
TEMP_PROOF="$LAST_BODY"

# Final snapshot
request GET /dashboard/state
DASHBOARD_BODY="$LAST_BODY"
request GET /integrity/root
ROOT_BODY="$LAST_BODY"

echo
echo "===== SUMMARY ====="
echo "total requests: $TOTAL"
echo "failed requests: $FAILED"
echo "final merkle_root: $(echo "$ROOT_BODY" | jq -r '.merkle_root // "n/a"')"
echo "final actuator states:"
echo "$DASHBOARD_BODY" | jq '.actuators // {}'
echo "last 5 guardrail events:"
echo "$DASHBOARD_BODY" | jq '.guardrail_events // [] | .[-5:]'
echo "block test status: $(echo "$BLOCK_RESULT" | jq -r '.status // "n/a"')"
echo "sprinkler block status: $(echo "$SPRINKLER_BLOCK_RESULT" | jq -r '.status // "n/a"')"
echo "allow test status: $(echo "$ALLOW_RESULT" | jq -r '.status // "n/a"')"
echo "gas proof verified: $(echo "$GAS_PROOF" | jq -r '.verified // "n/a"')"
echo "temp proof verified: $(echo "$TEMP_PROOF" | jq -r '.verified // "n/a"')"

if [ "$FAILED" -gt 0 ]; then
  exit 1
fi
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=5f848a5999aaa8f5b2325bf248e06bcd6da05e4bda2935b230be01cdd0a4d8bd7642081531f72b44c346d7dfcc1f4f58826f2eb2dce1c63b7597f9e411bb748f sig=tHyq8LE2f4WfgcJuEWrrwRHezc3K2y6+MubaME3bB6Cm9yRmpBy6qXESMnHGXynGo48ntkVNhSUDqn3NBRBn3Xjuka2p0e4iD1sVwP/93x2Mt+iUrTR6dTgFUUHlui4BofHh0luQL2DFWY06w5vUIuJILRObjipGmc3N3Ynbimfrv+dNq737atugLZa/JLlMr2EQZU2v2PjmGkPjYHK9MwzR3bjpmIf/6BqGM+/uWGdSH1eU4yskwuXdAPr3s3z1E5REZ92a/i4aorZSUZLPgNEhXhMelxkfgv+IitwIANgxqEbHdpWYDHtRmgVfsZybOZ0AXDjqLPjdtvFBnDsepXPhuRJb40sc47KiAs69cb2hHKvfFckHFFNr5d9s+AyJwQDtueUNmMdR80poeapJKply00lufpSQorNfDiDkrO5QW2t0pW7h/lktusNNL6sUK2MzgDlOLZd5pe8AOc4fpc1MrjLh1uhJtqJgSgnqIybjZSmB2TyEyYMQx9eeMwNRGtu4umCKVZbH3r+qyextSDysUUkVj2w74vmfPO6UYq6Tg7d2h8v13XrvrWdBubSSdc7LVBdsPRzdz7dJhlvBNTefgmpt8OeIhpjjOwnU4Vl6GqkUhwU8lrlxp3JFoitEZGyrdAYOdBY0fL8IbApK0Q1bGqc8a31ZhfQ46vt9NSB9rWQ1qtbo5qTPiUpXn5Bm0ZguLELqpIFe1FBSh5LTIWt4W9ETYUQoFF9MTxSWOv4pwkPrwz8rdyawpTGh00iclt94z9gpkv8cADn092GnukT5FAjNcfgdSGpHn6b132Bs1GYRConxPS4o+jPs29bSZG2sFg3tSPE3UHRwQnxeVwy0CKLXZtEIz85CrN7uBeOd1bWmG4DJFBc78Pb9VBizM20quCMtsIVdxzL2Y53r+fBTO1d3Hba2P9p2ij1OMXSG1xtftz+ga7gZ4mMX7UbhC0dAn+WtAm5Ag9zA3WQMkum3lqUGxPLeEqcrp6bITv2IrxXnYHJc8HLIpcYifVHAodkiNcWvIjeanh39PtYkJ8aKxIeSlyIzoYMxGopypU7xDkSpt7gGoci0x9V10qAsdGXiaANr+WEOvsYc+9BO951fH9ZIhQa7b1mQFOpd1hCyAXlcSkKfeKc9907X1aUJtzzlHe9DjHOaAkWG30u0miZqKdQ+GjzMy7Xw/grvsna8tQrZHMe9nv/fc76URAD2LcYT75Qq5kCMjeKD3YA7NYF4lMOXMYjN31CCM8XfXMhWz6P8C/9qEwgFT4m0aPvUWDyExycJvNjLzUy+8lSOKX29JwTAUB5ZNGBlnhLbhckvcCvu0tsZky7YfsNV878mAPudKHBxEeB19Vp0OSzkuQ==
