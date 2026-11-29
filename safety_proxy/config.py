"""Environment-driven configuration for the Probabilistic Safety Proxy."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
import tempfile


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class ProxyConfig:
    controller_url: str
    proxy_host: str
    proxy_port: int
    http_timeout: float
    watchdog_enabled: bool
    watchdog_interval_sec: float
    cache_ttl_sec: float
    empty_fire_agent_grace_sec: float
    audit_log_path: str
    default_token: str

    @classmethod
    def from_env(cls) -> "ProxyConfig":
        default_audit = str(Path(tempfile.gettempdir()) / "safety_proxy_audit.jsonl")
        token = os.getenv("CONTROLLER_AUTH_TOKEN", os.getenv("AGENT_TOKEN", "")).strip()
        return cls(
            controller_url=os.getenv("CONTROLLER_URL", "http://127.0.0.1:6060").rstrip("/"),
            proxy_host=os.getenv("PROXY_HOST", "0.0.0.0"),
            proxy_port=_env_int("PROXY_PORT", 8080),
            http_timeout=_env_float("PROXY_TIMEOUT", 4.0),
            watchdog_enabled=_env_bool("WATCHDOG_ENABLED", True),
            watchdog_interval_sec=_env_float("WATCHDOG_INTERVAL_SEC", 1.0),
            cache_ttl_sec=_env_float("SNAPSHOT_CACHE_TTL_SEC", 0.45),
            empty_fire_agent_grace_sec=_env_float("EMPTY_FIRE_AGENT_GRACE_SEC", 10.0),
            audit_log_path=os.getenv("SAFETY_AUDIT_LOG", default_audit),
            default_token=token,
        )
