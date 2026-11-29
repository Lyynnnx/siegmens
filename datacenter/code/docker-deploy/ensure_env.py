#!/usr/bin/env python3
"""
Make sure a deployment token exists, creating one the first time.

docker compose reads ``docker-deploy/.env`` on its own, and every container
gets the token from there (see autocompose.py), so nothing secret is written
into docker-compose.yml. ``.env`` is git-ignored.

    python ensure_env.py        # create .env with a random AUTH_TOKEN if needed

A token already exported in your shell as AUTH_TOKEN wins over the file, the
same way it does for docker compose. An existing weak or placeholder token is
refused instead of being silently replaced.
"""

import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from api.credentials import CredentialError, validate_token  # noqa: E402

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
KEY = "AUTH_TOKEN"


def read_env_file(path):
    """Return the value of KEY in ``path``, or None if absent or empty."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        return None
    value = None
    for line in lines:
        text = line.strip()
        if text.startswith(f"{KEY}="):
            value = text.split("=", 1)[1].strip().strip("'\"")
    return value or None


def append_token(path, token):
    """Add ``KEY=token`` to ``path`` (created owner-only if new), never overwriting anything."""
    existed = os.path.exists(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as handle:
        if existed and os.path.getsize(path) > 0:
            handle.write("\n")
        handle.write(f"{KEY}={token}\n")


def main():
    shell_value = os.environ.get(KEY, "").strip()
    try:
        if shell_value:
            validate_token(shell_value, f"{KEY} in your environment")
            print(f"[INFO] Using {KEY} from your environment.")
            return 0

        file_value = read_env_file(ENV_FILE)
        if file_value:
            validate_token(file_value, f"{KEY} in {ENV_FILE}")
            print(f"[INFO] Using {KEY} from {ENV_FILE}.")
            return 0
    except CredentialError as exc:
        print(f"[ERROR] {exc}")
        print(f"[ERROR] Fix it, or delete the {KEY} line so a new one is generated.")
        return 1

    append_token(ENV_FILE, secrets.token_urlsafe(32))
    print(f"[INFO] Generated a random {KEY} and saved it to {ENV_FILE} (git-ignored).")
    print(f"[INFO] Clients send it as 'Authorization: Bearer <{KEY}>'. Keep the file private.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=c9eb0d8ab78c317a5ab488b964c8516c9a79e719973e831c6698c0d3d4f5ed4d1adf0a3f8d394973d9935ce451c85d9eae3290cf16a0aa2b71c98c08a7d8ab32 sig=CCkCCxB5EUpH95avjJJju5gXOBa26LSXpH5rL8/yAv9GV5tabrmV/nHYO+F8GRcYNtvh6dG9U2oLuG8tqqr0cfpLC7NbB48ugj9zAOW0y9xPHMu4g4bMeJtajG3Az5Ba+66CrNPpSKmsBWsE5Do/DzeF9GRR65GZHOFVI9BMh1bRgkN9UdF8W7PZpZ8k9IzLuNk8zUF6xMNhhNOepoGHfMWto4I8GOj5+7Yi9N2fQCUvkqFhcrVy9Xl/NjPrBfQ+3Px1zvAju7k7Xq7W7GKyc/WfLIO8tEzFL7An+hLISqAzOT/Z0OBLJt+8CwP2re8PDjZN7+bXFq7WIDTs8RCGihGpHrwOG8sWNMfobU0EtM2XY8OBBiF2Y/8gyuY+pGUQIcp0AcTXzigc2lW2dFo5Unjs573IHPxH0N9etb6092gmOALF3PxUWU5uqlSISz5e+hElNMIwFocYwzvUZFCHieYQVZwX2PBeaBHU5GJncGyY/PElQJDGIeX72dMy5/8ZljY3nzxErhThWY4o8yR3YP/p6QgeJ5CS5DoMjLAp62jbvihS9T+6VgkODTZdvZF+teXttMG5x97dn0DsKXn98p9AeM275kQ1/K3xXPYf/V3rv61zL7HbbaMVxnGsZCfz+BHhM9Oa/UtoISfrIz8cYJuBggeEjmeZcriLQxT9i4/d4ruMWjDvlaE+pNur7qoymztC98KzV3hTqmoziv/CnXuMFICtxtr5e5AtIfs0s9Yg75famr4EzeoM1sPjfq9yOdK/MYrj3a+2nMwLemPsQUoS6qd4vUaHRTsxecnBg131KpeH92DOxrJaJk/FhqNWUdObDjpgX277o/nq6BzpXQsCV3GKHkxuYyE8UhopZ/wovuqqFcDUrou5SPlR4llub/6XPdEstx8ZgySy4KhEJxXUDDmDMFkzR6rAjetQRFlvYXA6DZfw2L5s45NJJRnzFrlxb+wo+3EMoXVfSQZtHjZFrV89hbPNqPdKEgGRwpVN7oFdk56BmI6IAn6X02Z3VBQaNqWhtVrhJQYztxq16Csg2BNbdIgr36CuRtlWgTwYdwNmSjWQ4lkbESX+ZF+CWtJANFqM+TVl8IATzcqUE/4VSYZ8gQqQCGtQCnePch/zrP19BV+Ib/VfpqTwOyPEn4sKWf/AEeLNecWbrmGRwGWwMmpSssRWZg8o+GVbNhMQyE3Ki+uspnY+k56fo0nKjoDVL4BSdqZVqvf9ByhG2My91NHcpUdLHRNyJ6ZVA+MD52yAntrP8bSI3z8aitoybAolZ2oEPMUTP4LI4+DO8NKwpe7unyKa5M6ZsIztpeZHUcEtsNhxnf2Xm4b0uz7f/ASiE6WQifCKuB8xIjHxpA==
