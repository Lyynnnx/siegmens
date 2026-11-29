"""Thread-safe HTTP client for public Datacenter Controller endpoints with TTL caching."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Mapping, Protocol

import requests


class PlantBackend(Protocol):
    """Protocol implemented by both HTTP PlantClient and direct in-process test harness."""

    def fetch_capabilities(self, auth_header: str = "", use_default_auth: bool = False) -> Mapping[str, Any]: ...
    def fetch_snapshot(self, auth_header: str = "", force: bool = False, use_default_auth: bool = False) -> "PlantSnapshot": ...
    def send_command(self, actuator_name: str, value: int, auth_header: str = "", use_default_auth: bool = False) -> dict[str, Any]: ...


@dataclass(frozen=True)
class PlantSnapshot:
    readings: dict[str, float]
    quality: dict[str, Any]
    actuator_details: dict[str, Any]
    fire_states: dict[str, Any]
    version: int
    fetched_at: float


class HttpPlantClient:
    """Talks strictly to documented participant endpoints on the Controller."""

    def __init__(
        self,
        controller_url: str,
        timeout: float = 4.0,
        cache_ttl_sec: float = 0.45,
        default_token: str = "",
    ) -> None:
        self.controller_url = controller_url.rstrip("/")
        self.timeout = timeout
        self.cache_ttl_sec = cache_ttl_sec
        self._default_auth = f"Bearer {default_token}" if default_token else ""
        self._lock = threading.Lock()
        self._cached: PlantSnapshot | None = None
        self._cached_auth: str = ""
        self._capabilities: dict[str, Any] | None = None
        self._session = requests.Session()

    def _headers(self, auth_header: str = "", use_default_auth: bool = False) -> dict[str, str]:
        hdr = auth_header.strip()
        if not hdr and use_default_auth:
            hdr = self._default_auth
        return {"Authorization": hdr} if hdr else {}

    def remember_valid_auth(self, auth_header: str) -> None:
        hdr = auth_header.strip()
        if hdr and not self._default_auth:
            self._default_auth = hdr

    def has_token(self) -> bool:
        return bool(self._default_auth)

    def _get(
        self,
        path: str,
        auth_header: str = "",
        use_default_auth: bool = False,
        **params: Any,
    ) -> dict[str, Any]:
        resp = self._session.get(
            f"{self.controller_url}/{path.lstrip('/')}",
            headers=self._headers(auth_header, use_default_auth=use_default_auth),
            params=params or None,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        if auth_header.strip():
            self.remember_valid_auth(auth_header)
        return resp.json()

    def fetch_capabilities(
        self, auth_header: str = "", use_default_auth: bool = False
    ) -> Mapping[str, Any]:
        caps = self._get("capabilities", auth_header=auth_header, use_default_auth=use_default_auth)
        with self._lock:
            self._capabilities = caps
        return caps

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached = None

    def fetch_snapshot(
        self,
        auth_header: str = "",
        force: bool = False,
        use_default_auth: bool = False,
    ) -> PlantSnapshot:
        eff_auth = auth_header.strip() or (self._default_auth if use_default_auth else "")
        now = time.monotonic()
        with self._lock:
            if (
                not force
                and self._cached is not None
                and eff_auth != ""
                and eff_auth == self._cached_auth
                and (now - self._cached.fetched_at) <= self.cache_ttl_sec
            ):
                return self._cached

        r_json = self._get("sensors/readings", auth_header=auth_header, use_default_auth=use_default_auth)
        a_json = self._get("actuators", auth_header=auth_header, use_default_auth=use_default_auth)
        try:
            e_json = self._get(
                "simulation/events",
                auth_header=auth_header,
                use_default_auth=use_default_auth,
                limit=30,
            )
        except requests.RequestException:
            e_json = {}

        snap = PlantSnapshot(
            readings=dict(r_json.get("readings") or {}),
            quality=dict(r_json.get("quality") or {}),
            actuator_details=dict(a_json.get("details") or {}),
            fire_states=dict(e_json.get("fire_states") or {}),
            version=int(r_json.get("version", 0)),
            fetched_at=time.monotonic(),
        )
        with self._lock:
            self._cached = snap
            self._cached_auth = eff_auth
        return snap

    def send_command(
        self,
        actuator_name: str,
        value: int,
        auth_header: str = "",
        use_default_auth: bool = False,
    ) -> dict[str, Any]:
        resp = self._session.post(
            f"{self.controller_url}/actuator/{actuator_name}/command",
            headers={
                **self._headers(auth_header, use_default_auth=use_default_auth),
                "Content-Type": "application/json",
            },
            json={"value": int(value)},
            timeout=self.timeout,
        )
        if resp.status_code in (401, 403):
            resp.raise_for_status()
        if auth_header.strip() and resp.status_code < 400:
            self.remember_valid_auth(auth_header)
        self.invalidate_cache()
        try:
            return resp.json()
        except ValueError:
            resp.raise_for_status()
            return {"status": "error", "reason": f"HTTP {resp.status_code}"}
