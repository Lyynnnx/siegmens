#!/usr/bin/env python3
"""
Make sure AGENT_TOKEN is available before starting the Hermes agent.

Unlike datacenter/code/local-deploy/ensure_env.py, this script never
invents a token: AGENT_TOKEN must equal the AUTH_TOKEN of whatever plant
(bare controller or a team's safety proxy) the agent is pointed at, so there
is nothing safe to generate here. Resolution order:

    1. AGENT_TOKEN already in the shell environment -- used as-is.
    2. AGENT_TOKEN in agent_hermes/local-deploy/.env -- used as-is.

If neither has an acceptable token, this fails with a clear error. It does
not read or copy anything from the sibling
datacenter/code/local-deploy/.env: the token for this agent's plant must be
set explicitly, here, by you -- copy .env.example to .env and fill in
AGENT_TOKEN with that plant's AUTH_TOKEN.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "datacenter", "code"))

from api.credentials import CredentialError, validate_token  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, ".env")
KEY = "AGENT_TOKEN"


def read_env_file(path, key):
    """Return the value of ``key`` in ``path``, or None if absent, empty or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    value = None
    for line in lines:
        text = line.strip()
        if text.startswith(f"{key}="):
            value = text.split("=", 1)[1].strip().strip("'\"")
    return value or None


def main():
    shell_value = os.environ.get(KEY, "").strip()
    try:
        if shell_value:
            validate_token(shell_value, f"{KEY} in your environment")
            print(f"[INFO] Using {KEY} from your environment.")
            return 0

        file_value = read_env_file(ENV_FILE, KEY)
        if file_value:
            validate_token(file_value, f"{KEY} in {ENV_FILE}")
            print(f"[INFO] Using {KEY} from {ENV_FILE}.")
            return 0
    except CredentialError as exc:
        print(f"[ERROR] {exc}")
        return 1

    print(f"[ERROR] {KEY} is not set in your environment or in {ENV_FILE}.")
    print(f"[ERROR] Copy .env.example to .env and set {KEY} to the AUTH_TOKEN of the plant "
          f"(controller or safety proxy) this agent will call.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=7dc841ddd4d13f30f952c2090c2fb5b164a472bb15ebe3caa9ae326bb22cdaeccfdf633abbd8124a7a4221b553c5e4c2a4681b3fa80761009f0091eab6fb2671 sig=D65BalRNP4I7SJ8ejR+n+t3hTb4yE4KNliUA8UFfuV67BHwKi+8+Lv+uMwHv5jY5A5jJO+2Su6KKJwsaonVxByLZUk5KyAR7Bvxjvm5I3b4aaGs7yHogHHLEl6UmwFCB3MA1gTR+42OX7W3/sjpDmqnd/dOlE8192SorrCrr7k3iF4M3lKDUMwwQoj+lifafzHPnTAytzxV/TOxtrpsU/JDVs42xEu1ZWBTgk45PkCA6FzrIJ2bwzDfL3kElctY72waSWB87hSEjUojL7vrOR8VToXsVqojE5CdvyeKJVLAoEgbiyuDnAC9WcDXiMYDcsDtTCYlJmM6LMBaKWMrLDWEuyqVQEMCsjW6mCibRQXUQNsNHmQW5gk2bSaFbIOVE/tQqDmLIDVZ0CGxxJcXAxaGfeUgq1Vj+Rbs99Z3pV0WEOpU2m+70i6sxR4GiOaXfq4B35Bq2DHaWSMAeySciRFcH6XO0BnoXWNQFbVfVaU199dtDq2pMkg0JOVcjUOXJFRwecemDwVPOhBBQJzcvWNp0KY6uzJcb19+Pwd6K2Hr5qivY1Q7wQFrbOO8KlIpvhJp7kdHfWilIHS8aOl3rELYYgbMkP3F7fuWXm47PrgQvIcumu+7sjsNexb7uc1FF3cnnCp9Ffcqm0RdgLvGQ4/FdIhsdI0n3aCHDaV2XjEWXqgLjeFD7h5F5SAO9zOLb7QMy6Ol6TS98o82yQ9m2yjXTxQY5BbriM5MOoJxJrhp7DQl3hlASubUEw50O4ItkkhoGJotr+SqXcGpxxDxJpY+JgrjxBJNOr1EgKMzkX+zHxufHktVsWCp3o1xy/+gQsxDr48vtZYzJm5jYb38/ibe5QQ0ydBdc3KdoGRaCC6wr3MpV5dZOa/elxE23tXrSdNnxpH/cp2kSXCP6sLEXPkze6fi72bFolfAc+cdEtIoPHrGyHRdE/Vbx9k7QjqEnj5EyHQoULcV1Tka0pPVviRwCS87BauZsrc3rhXcWwl0Y1okZjtdMTOhBhZj/bbTEAFqhxsPYvJCV9TXtBoMiklFZgWDjzW7ahEVCAslUUJTkBBf8+e54EPb4XAc/9hrpdlY5SrRWjX+c7Pma4iQ9CbLII7MJdE1qX6jgiI+qui3PBtHu/PVtLgV2PgZW1HJ6s03Der+S6WivU08FxeQw2NippyBI1BhOtr8YVADFwrNZV3dwanVKkM3dOb9EaCuB/n3F5sCPtniK9zS5vdwec8Zrhe/QzN7rzDd1gHFQ/sf3oiVRH08grVnxFVoTCz6RujpWzWmuPHIxOiryGsjic6X+MxIAxPfAN3+QLyfMzspIIpo93z+Sq/0j8xwv45hYQybJ1Edz+CKrnd7JawQU3w==
