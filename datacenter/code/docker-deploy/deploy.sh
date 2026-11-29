#!/bin/bash

echo "[DEPLOY] Checking team_id.txt..."
if [ ! -f team_id.txt ]; then
    echo "[ERROR] team_id.txt missing. Please create it with a valid team ID (1–254)."
    exit 1
fi

TEAM_ID=$(cat team_id.txt | tr -d '[:space:]')

if ! [[ "$TEAM_ID" =~ ^[0-9]+$ ]]; then
    echo "[ERROR] team_id.txt must contain a number."
    exit 1
fi

if [ "$TEAM_ID" -le 0 ] || [ "$TEAM_ID" -ge 255 ]; then
    echo "[ERROR] team-id must be between 1 and 254."
    exit 1
fi

echo "[INFO] Using TEAM_ID = $TEAM_ID"

REALISM_PROFILE="${SIMULATION_REALISM_PROFILE:-realistic}"
case "$REALISM_PROFILE" in
    conservative|realistic|harsh) ;;
    *)
        echo "[WARN] Invalid SIMULATION_REALISM_PROFILE='$REALISM_PROFILE'. Using 'realistic'."
        REALISM_PROFILE="realistic"
        ;;
esac

echo "[INFO] Using SIMULATION_REALISM_PROFILE = $REALISM_PROFILE"

echo "[DEPLOY] Checking AUTH_TOKEN..."
python3 ensure_env.py || exit 1

echo "[DEPLOY] Generating docker-compose.yml..."
SIMULATION_REALISM_PROFILE="$REALISM_PROFILE" python3 autocompose.py

echo "[DEPLOY] Stopping and removing old containers (if any)..."
docker compose down --remove-orphans

echo "[DEPLOY] Building all containers..."
docker compose build

echo "[DEPLOY] Starting all containers in detached mode..."
docker compose up -d

echo "[DEPLOY] Waiting for controller to complete sensor discovery..."

sleep 15 

echo "[DEPLOY] Deployment complete."
echo "[DEPLOY] Controller: http://127.$TEAM_ID.254.1:6000"
echo "[DEPLOY] Dashboard:  http://127.$TEAM_ID.254.2:8000"

echo "[DEPLOY] Displaying controller logs for discovery status:"
docker logs controller | grep "sensors discovered" | tail -n 5
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=7b7ce9680c512ec339d2a89e52acf167986acce7c122ef3b1a7ff3d8b4c5d7d64f1f355d9bd178e896c5a3fab26f7283620dd2f58d2e1be7c177ea1b41506629 sig=YDLOuG5FaJZhHCIKq0DtS1VN6T21D4sUuYrioAaJmn+Xb1sfcSWDaQuAg1GVfbeDatf8gEdthr7hyDuvogwvJdAfC4a51I5KtISeOm8mWx2v5G9UFErdF0feENtraxgnDrRAYv/RsJvK7JFkXE7QRCGtQQsjp/u2PuPX2jIjDGu//vVPKQKnb1WNhJTRauGQ6sqgBvnNiF/V0psSKuEGTurnJwmj2z2u54hoTNCAqDov86Mtk5HtPeKT3uCzIp+RJFvTxDiw0w787lVBos7z+UqgEkYPqqzqpWUY/rY5zsmWkKR0xLfk21kldBCvZcG6zV2EsHQGKC6KBXPpByUsMyW0QTZ/VbfIew5VCuM+2qDn9o4gJU3hElRXZxDqXgcIWjmyfsaSkKK51Z/qBLMhOTPVCbh/b8Vhwb96DQBr0Y0VT4rPlOVBnhuCy0FJimaO9xr9sB2PuvnXvW4gkItuC4KOWz5UYUQuZOMklupVm4uub/usWJ1veC+1LW109E7L1mGw3oNjZaNBdHNTHiAxQpDF102VDgZiL4P8/uqOL1EKSkFcMaknOAzxE8hOpFV935MPclePGwQYYVSkvfnBxZnY5g5VkjWWZrYIphr4AKyO/xNKrRD/Bjqw9Pacncni8Auqp4L6OInTzYvIdzZ2nlpa3voN3unm7ZvY730wZNBuH8qp1hcUAhvCXSMflW7ImihywCwnTCNkutwjbSXZTXvUI0DaDft34/9+Ua6d+1gOFadbFn1jtK33KQThysSoW8nPARInJ9jigFDjhxEC5SspV+C0Hxvcr7VEm39DY2KbgtSvJdALf4wyKoDARJWWjlK5tK0DZQZ4RBBgjd/4FBWHhUwvrbkCmX38ICb1F1VuZ9rY+Xt5HXd/ynhMekK3yWJQuKCkuUpKpTReyAUn1pth09u75sRoV7lDVhz5hrFho5+evqx2hGOOb+vWsy5PZrDi4YOnTM9s7OTJ1LCmXZ6Q2XRYWuWHTDaUpWLo9LAFHlBduXumGheXLsRJ1LjrooFVKTr7dwV0b8FUZEKwWvk0gORKR1j6M2SGXNK2Bh6WJdJNZWg3h7CXm6HvK/hIacrQ8m5TSZEhbj7HeEOwt+Lx73hX18Ql2zn1jrkzQTMK8gSu/hXsfYrRRR1dEq5z0cxIUgmqm8/X8MB6j9oPcwSgG3cD2kbSWk4q0SFTQDs8o9WjKOBMET1dqWpaIp8HkLKq2O7X51LSyRl6cFHUZZHNUHx1W1Iejo6OP4XcSr8rlPGeY8jeK9BFx3zIM6vrgs0aFTyKo0519BHdKorqBK9Hbo468RPqmXj6hfDFsXvcuzstqHnN/ZWx3ayOgVS23wS+5qQ1h8Q9b9zmgyAPFA==
