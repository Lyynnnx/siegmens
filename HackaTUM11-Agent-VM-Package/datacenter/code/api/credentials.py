"""
Shared-secret handling for every service in the data center.

No service has a built-in default token. A token comes from the environment, or
from a file (the Docker/Kubernetes secrets convention), and a service that has
none refuses to start. The same loader also rejects tokens that are obviously
guessable, so a copied example value cannot reach a deployment unnoticed.

    AUTH_TOKEN=<token>             # inline, convenient for local runs
    AUTH_TOKEN_FILE=/run/secrets/x # file holding the token, kept out of `env`

Setting both is an error: it would be unclear which one wins.

This module imports nothing outside the standard library, so the dashboard
image (no Flask) can use it too.
"""

from __future__ import annotations

import hmac
import os
import re
from collections.abc import Mapping
from typing import Final

MIN_TOKEN_LENGTH: Final[int] = 16

# Values that appear in docs, examples and old defaults. Compared lower-case.
_PLACEHOLDERS: Final[frozenset[str]] = frozenset({
    "secret", "password", "passw0rd", "token", "changeme", "change-me", "admin",
    "test", "example", "default", "letmein", "12345678", "1234567890123456",
})
_PLACEHOLDER_PREFIXES: Final[tuple[str, ...]] = ("change-me", "changeme", "your-token", "your_token")
_ALLOWED_CHARS: Final[re.Pattern[str]] = re.compile(r"[\x21-\x7e]+")  # printable ASCII, no spaces

GENERATE_HINT: Final[str] = (
    'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
)


class CredentialError(RuntimeError):
    """A required credential is missing or unacceptable. Never contains the value."""


def validate_token(value: str, name: str = "token") -> str:
    """Return ``value`` if it is an acceptable token, else raise ``CredentialError``."""
    if not value:
        raise CredentialError(f"{name} is empty. {GENERATE_HINT}")
    if not _ALLOWED_CHARS.fullmatch(value):
        raise CredentialError(
            f"{name} must be printable ASCII without spaces or line breaks. {GENERATE_HINT}"
        )
    lowered = value.lower()
    if lowered in _PLACEHOLDERS or lowered.startswith(_PLACEHOLDER_PREFIXES):
        raise CredentialError(
            f"{name} is a well-known placeholder value and is not accepted. {GENERATE_HINT}"
        )
    if len(value) < MIN_TOKEN_LENGTH:
        raise CredentialError(
            f"{name} is too short ({len(value)} characters, minimum {MIN_TOKEN_LENGTH}). {GENERATE_HINT}"
        )
    return value


def load_token(name: str, env: Mapping[str, str] | None = None) -> str:
    """
    Read the token called ``name`` from ``$name`` or from the file named by
    ``$name_FILE``, validate it and return it. Raises ``CredentialError``
    (a message safe to print) when it is missing, ambiguous or too weak.
    """
    source = os.environ if env is None else env
    inline = source.get(name, "")
    file_var = f"{name}_FILE"
    path = source.get(file_var, "")

    if inline.strip() and path.strip():
        raise CredentialError(f"Set either {name} or {file_var}, not both.")

    if path.strip():
        try:
            with open(path.strip(), encoding="utf-8") as handle:
                value = handle.read().strip()
        except OSError as exc:
            raise CredentialError(f"{file_var} points to an unreadable file: {exc.strerror or exc}") from None
        return validate_token(value, f"The token in {file_var}")

    if inline.strip():
        return validate_token(inline.strip(), name)

    raise CredentialError(
        f"{name} is not set. Provide it via {name} or {file_var}; the service has no default. "
        f"{GENERATE_HINT}"
    )


def tokens_match(provided: str, expected: str) -> bool:
    """Constant-time comparison, so response timing does not leak the token."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=51122e16606b4a43e5dfc419374d1acbee39068b743d3c33d083480be26f95b5eaff1c78a4b78fc3d2afa784ea4d309362c0dcae989cfd65c818fa37d856dd3d sig=DTgm+z2cxgdbcayJe4EExhPvXd99uS5cvZNvXA4Zn1WuSRmyDIUo6qNXe65SuQJ7yzd5Ik8EOFB4GDbY3/v9eK+OPlwGrrM9CZCk6uNNCXkCfdNVqFt3IOUqKIYKozKrRT1L3R27X0yHK7dT/O2NbP8qgXPLqSbmi0uHB4k8qZp6XK9fBe6zC1V+hc5SidVJXcs5bJlPt/ONMRJcZW8C8AbtvIr7PAciKXlayMe/6zBHxiT9QX+m4bJvKXoo0lqlFFsOT3Whc1R8PgrpCNpnMhKtczT4N6SlQZj32GpL6WuBjDxDy8jNxqCDs0/4iTBg5/WzlfpLIMH1LRReQAagVckzfDm9OaMFy1uPkjC5QA4w3fN9+HIe1K+zgie80QdvDzUnDheZRjbcVUJcM7xDbwAn1GpKlr9aYC+3BCuaZdj1SPP4+GGHU3Ka2+dciYEKPi3nglxErmjLrA+2ubueKmRV01bYYQVTUhiScRMLmi/BsGosgASsy0QD8Nt6KYw2bH9wBLDMMRtgYTkBeqZxm7BVus/wcPdOmU2Cig3HP/Gv1Xow9h+14Eh3/RRwhvIgcuBtkMokJ5IfEr7uMgnUgW5BDtnx4EQNZ0wUDXuvAzhW1s3E4q6sgmdhVrIwUchT4d7cg2+vmbk88Von31GnBnz8CyEA2f38QztgYsL9r2AF7hPk+p/dtQ+wNxFnv/UYkI8qRtGq8CULvO2ohQlj2xsmJpQ15PcFlZx52F5joB58xJukrvLdJiHGJXBpYBDzzsABPcBFMuIvWS6r/sPaWZHKP2xAb4Qm7EkKs2KthgQyNm6OhtIuVHbqf5NZFcvLbP73Eyo8Pk3gAuDYMLMEbZbdBWvVCMhz+R5YlVx0+2H6LviefeiS4EF6z+MGLxSKO8my3CNvecGdxxWLiKFjPBYHHtWiLtZXe5djXlfJEeBe9JE8Utw82j75A09/G9374qGQbjRie/vQGHlYjQSGpVHU4jEbNdJWcFbemjRGabCxs0KgAE1vLJggV8s/a885SshutSIDMvdlGvfJat0LbcgWuEvEVenQZv9Jm0RgsorGHAmISO7vHBMea7y95gNV9/YlHpNz/yPfi0JbJtgcn6VxJosOjZPKUWYJZ7yUyovP4t1nbpXCmNwN8xO1w5zOhfXqI0csb0pGk0+nq/Q4NenJJwPcn7fyFexxBUnYkhFrtBb8BOSr7Ei0m9OqytB52OqqFquHXTjhpHsl3R8AyNnFJca9Li1WrapQY6qaTVzzRHhaY0XRjHg4EN99rp+xilahcEwo55C5tJ7i8WoQNwWtGJrUaa6ZmQnYG/CTo1ztKvdahYSUa8mKUqSHW8HBXFA+oAGYaCV/vECB5z5cJw==
