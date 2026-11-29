# controller token runbook

This runbook covers token configuration and rotation for controller API access.

## Current auth model

- Controller routes require `Authorization: Bearer <token>`.
- Token source: env var `CONTROLLER_AUTH_TOKEN`, or `CONTROLLER_AUTH_TOKEN_FILE`
  pointing to a file that holds it. There is no default: if neither is set, or
  the token is shorter than 16 characters or a known placeholder, the service
  refuses to start. Comparison is constant-time.
- Docker: `docker-deploy/.env` (`AUTH_TOKEN=`, created by `ensure_env.py`) feeds
  the controller, dashboard and sensors. It is git-ignored and excluded from
  image builds by `datacenter/code/.dockerignore`.

## Initial setup

Generate a random token (the Docker deploy scripts do this for you):

```bash
export CONTROLLER_AUTH_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

Pass it to controller and dashboard services in deployment environment.

## Rotation procedure

1. Generate new token.
2. Update deployment env to use the new token for:
   - controller service
   - dashboard service (controller calls)
   - automated test scripts/clients
3. Restart controller and dashboard.
4. Verify with:

```bash
curl -s -H "Authorization: Bearer ${CONTROLLER_AUTH_TOKEN}" \
  http://127.0.0.1:6000/simulation/state | jq
```

5. Invalidate old token by removing it from all clients/secrets stores.

## Validation checklist

- Unauthorized request returns 401.
- Authorized request returns 200.
- Dashboard can still load `/dashboard/state` through backend proxy.

## Security notes

- Do not commit tokens into git.
- Use secret manager or deployment-time env injection.
- Rotate after event and after any suspected exposure.
