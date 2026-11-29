#!/usr/bin/env python3
"""
Make sure a local deployment token exists, creating one the first time.

start.sh / start.ps1 source ``local-deploy/.env`` before launching the
controller and the dashboard, so both get the same ``CONTROLLER_AUTH_TOKEN``
from one place. ``.env`` is git-ignored (and excluded from Docker build
contexts, see ``.dockerignore``): it never leaves this machine.

    python ensure_env.py        # create .env with a random token if needed

A token already exported in your shell as CONTROLLER_AUTH_TOKEN wins over the
file, the same way docker-deploy/ensure_env.py treats AUTH_TOKEN. An existing
weak or placeholder token is refused instead of being silently replaced.

This mirrors ``docker-deploy/ensure_env.py`` for the local (non-Docker) case;
see that file for the Docker Compose deployment equivalent.
"""

import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from api.credentials import CredentialError, validate_token  # noqa: E402

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
KEY = "CONTROLLER_AUTH_TOKEN"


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
    print(f"[INFO] Clients send it as 'Authorization: ******'. Keep the file private.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=a7dedf05e9cd08f6f56250759d4f20cae264fb65539b64815e5d4eacee3f8953d33708832c9a83293171829a5f7c4c8ac11a5ed630492321345034fd69c27bff sig=Z62hKP/3NspQjd/CcGfIn8Dwri13ZtllMihnNEUG9waByOVnl6Ax268mhXvm6IitUgUE+BEvGdfr9tYR3YY6IxygBJxhudwbmD44nzILIKiEAngkqBiGJ5lby3ZCe1q/eVTU2cbcf+pse2Xxy0rLeJDIKgtQRYlF1iOElSrteYdWgGEh83RRrhelZnwqc1YnYuKbjPJyOKmSnrDdNxcxuNuH9BmnBzfmGx85x32g+JObwOry+r2Yg+ZRfpgmk14YI0/Cm9yCDBY/JX7A3IcGokk1gaVYB0mlVaQaF7O/jjqUnrorn3eBvBz1Yg50j8P30uPP4eQU8X+iUFl0isNKq2zUM5vfgPGUN1RntIWvrpZRmQvW5kKT35IgimYmuXbkYW8pZilxwDV5lzteGqWq5twqADiERcf7/T0XnOeRogBgaacf2skUqR431+sCtC5Ws5xm9HCBthd1VgoJ8+MLBkEtKvvQu5vk4gLB2OwemM/61fkG6OuYAhLZ3+KwU7iV3z+Px63jKb5SmQIsf1uZrSEcDa3PnyI+w+TST4Ai4mr07RQUW84kh6p3ZlCtTPtlYo0BZvW5GeVro76tZ2+ud0k3fJCytGAvSiF0ahSXr6Do2PDMs9SRuNS64ICcMJ5tWXo0OKYgTJ7oDjifNo1qKJklvA8EHcq3WEYdXs0PEzycVzMw3C/1NbMl+iIIo4kbAolHvZg36IYovUK+ad7HiSgFOleltcXAZ2cxRk0GVY3RXW2LR0Q2v7jF6/glX+GZOy0UXNuoPIhsS3x34WHAKDbRRyNp6XJgd3rrPdOfaLPpS7izp9GNxKIQkU8m9syLYKOLxZb2lTeCYYIvkG5hqwl/x+4YKLwiX9mQrjEiD39eZN3YjtlPcF5ZHKozmFfh1KQWqwMXDtLaVtlogmL34qEwPLq5Yipi0QB1QOY1bqhoIZylR7mdFYgTFxrMgmG+kBf5T+ctweqIndfFdo8cPUu1MQw2LV9szGzCFK+2IwmKqBv7E5Jsyhu4H2aL+a616CQEDennOYjx3p3ou+nrV93fB8MmQKqnzYWWa92i4ztCMWrkF3oSMO52usigDSq4NaSkFGQ2V9jpwnD8QR5DKkSzJ/jVU43nzNaI+Xe/KmB3QYLbXMXwv9ACwOGG4qesqRwOr/6D1a17BYhs2umG5hGSyDkEE+LhetqPXzaPg3RJ/t4UN/2pxvI7LleM5sY22wUtEMC1eR0tktzydH10GitVXUWZOY+hXK4gpNJwzYM46VOCqZfLRFyxeMVUAyeIOXNtN/KGoKY/opbW70bq8ZJakeQdhyFV4MwLDWqu5Khmot8i1MIaGGT5C4MOB1vhQnUP+anKj1RXRZk7EUjmyg==
