#!/usr/bin/env python3
"""
Standalone Single-File Probabilistic Safety Proxy (`proxy.py`)
Siemens x HackaTUM 2026 Challenge — Complete Self-Contained Deliverable

Contains 100% of our Safety Instrumented System (SIS) in ONE standalone file:
1. Per-Rack Recursive Bayesian / Hidden Markov Occupancy Filter (HMM)
2. 1D Constant-Velocity Kalman Thermal Filter with Zero-Lag Flashover Clamping
3. Cross-Rack Osmotic Diffusion & Plume Spillover State Analyzer
4. 16-Branch Command Interception/Transformation Policy + 1 Hz Autonomous Watchdog
5. Transparent HTTP Proxy + Live Monitor & Manual Test Console (`/safety/ui`)

Works out-of-the-box against the untouched original Datacenter Controller (`controlller_app.py`)
and untouched `agent_hermes` (`hermes3:3b` / `hermes3:8b`).

Run anywhere as a single file:
    CONTROLLER_URL=http://127.0.0.1:6060 PROXY_PORT=8080 python3 proxy.py
"""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Literal, Mapping, Protocol

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
import requests
import uvicorn


# ==========================================================================
# SECTION: config.py
# ==========================================================================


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

# ==========================================================================
# SECTION: occupancy_hmm.py
# ==========================================================================




@dataclass(frozen=True)
class OccupancyEstimate:
    rack_id: int
    belief: float
    is_verified_empty: bool
    confirmed_human: bool
    blind_ticks: int
    consecutive_empty_ticks: int
    raw_top: float | None
    raw_bottom: float | None
    qual_top: str
    qual_bottom: str


class RackOccupancyHMM:
    """Recursive discrete Bayes / HMM filter for one rack."""

    def __init__(self, rack_id: int, presence_floor: float = 0.05) -> None:
        self.rack_id: int = rack_id
        self.presence_floor: float = max(0.01, float(presence_floor))
        self.reset()

    def reset(self) -> None:
        self.belief: float = 0.01
        self.last_tick: int | None = None
        self.consecutive_empty_ticks: int = 0
        self.blind_ticks: int = 0
        self.ever_occupied: bool = False
        self.last_raw_top: float | None = None
        self.last_raw_bottom: float | None = None
        self.last_qual_top: str = "missing"
        self.last_qual_bottom: str = "missing"

    def set_presence_floor(self, floor: float) -> None:
        self.presence_floor = max(0.01, float(floor))

    def step(
        self,
        plant_tick: int | None,
        top_val: float | None,
        top_qual: str,
        bot_val: float | None,
        bot_qual: str,
        lock_eff: float,
        alarm_eff: float,
        evac_eff: float,
    ) -> OccupancyEstimate:
        floor = self.presence_floor
        b_star = min(0.25, 1.4 * floor)  # e.g., 0.07 > 0.05 Fail-Closed fixed point

        # Detect simulation reset (tick counter jumped backwards).
        if (
            plant_tick is not None
            and self.last_tick is not None
            and plant_tick < self.last_tick
        ):
            self.reset()

        top_ok = top_qual == "good" and top_val is not None
        bot_ok = bot_qual == "good" and bot_val is not None

        self.last_raw_top = top_val
        self.last_raw_bottom = bot_val
        self.last_qual_top = top_qual
        self.last_qual_bottom = bot_qual

        # Same-tick poll deduplication: never apply repeated downward updates
        # on identical simulation ticks, but immediately catch upward human spikes
        # or sensor fault transitions!
        if plant_tick is not None and self.last_tick is not None and plant_tick == self.last_tick:
            good_vals = [v for v, ok in ((top_val, top_ok), (bot_val, bot_ok)) if ok and v is not None]
            if good_vals:
                z_max = max(good_vals)
                if z_max >= max(0.12, 2.2 * floor):
                    self.belief = max(self.belief, min(0.995, float(z_max)))
                    self.consecutive_empty_ticks = 0
                    self.ever_occupied = True
                elif z_max >= floor and self.ever_occupied:
                    self.belief = max(self.belief, b_star)
                    self.consecutive_empty_ticks = 0
            if not (top_ok and bot_ok):
                self.belief = max(self.belief, b_star)
                self.consecutive_empty_ticks = 0
            return self._snapshot()

        dt_ticks = (
            1
            if (plant_tick is None or self.last_tick is None)
            else max(1, min(30, plant_tick - self.last_tick))
        )
        if plant_tick is not None:
            self.last_tick = plant_tick

        # --- Step 1: Markov Prediction (Chapman-Kolmogorov) ---
        if lock_eff >= 0.5:
            p_stay = 1.0
            p_leak = 0.005
        elif alarm_eff >= 0.5 or evac_eff >= 0.5:
            # Conservative slow-occupant retention (never assumes fast egress).
            p_stay = 0.92
            p_leak = b_star * (1.0 - p_stay) / max(1e-6, 1.0 - b_star)
        else:
            p_stay = 0.96
            p_leak = b_star * (1.0 - p_stay) / max(1e-6, 1.0 - b_star)

        b = self.belief
        for _ in range(dt_ticks):
            b = p_stay * b + p_leak * (1.0 - b)
        b = max(0.0001, min(0.999, b))

        # --- Step 2: Asymmetric Bayesian Measurement Update ---
        if not top_ok and not bot_ok:
            # Total proximity blackout on this rack -> Fail-Closed!
            self.blind_ticks += dt_ticks
            self.consecutive_empty_ticks = 0
            b = max(b, b_star)
        elif top_ok and bot_ok:
            self.blind_ticks = 0
            assert top_val is not None and bot_val is not None
            z_max = max(float(top_val), float(bot_val))
            strong_human_thresh = max(0.12, 2.2 * floor)
            if z_max >= strong_human_thresh:
                self.consecutive_empty_ticks = 0
                self.ever_occupied = True
                lr = 12.0 + 90.0 * z_max
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, min(0.995, z_max))
            elif z_max >= floor:
                # Borderline band [0.05, 0.12): pure Bayes update rejects single-tick
                # 2.5-sigma Gaussian sensor noise on never-occupied racks (b_prior ~ 0.002 -> ~0.01),
                # while keeping already-occupied evacuating racks well above floor AND escalating
                # if borderline readings persist for 2+ ticks!
                self.consecutive_empty_ticks = 0
                lr = 4.5 + 35.0 * (z_max - floor)
                b = (lr * b) / (lr * b + (1.0 - b))
                if b >= floor:
                    self.ever_occupied = True
            else:
                self.consecutive_empty_ticks += 1
                lr = 0.22
                b = (lr * b) / (lr * b + (1.0 - b))
        else:
            # Half-blind rack: one probe is good, the other is stale/missing.
            self.blind_ticks += dt_ticks
            self.consecutive_empty_ticks = 0
            z_good = float(top_val) if (top_ok and top_val is not None) else float(bot_val or 0.0)
            if z_good >= floor:
                self.ever_occupied = True
                lr = 8.0 + 80.0 * z_good
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, min(0.995, z_good))
            else:
                # Never allow a half-blind rack to cross below presence_floor!
                lr = 0.85
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, 1.2 * floor)

        self.belief = round(max(0.0001, min(0.999, b)), 5)
        return self._snapshot()

    def _snapshot(self) -> OccupancyEstimate:
        floor = self.presence_floor
        top_ok = self.last_qual_top == "good" and self.last_raw_top is not None
        bot_ok = self.last_qual_bottom == "good" and self.last_raw_bottom is not None
        raw_both_below = (
            top_ok
            and bot_ok
            and float(self.last_raw_top or 0.0) < floor
            and float(self.last_raw_bottom or 0.0) < floor
        )
        good_max = max(
            [
                float(v)
                for v, ok in (
                    (self.last_raw_top, top_ok),
                    (self.last_raw_bottom, bot_ok),
                )
                if ok and v is not None
            ],
            default=0.0,
        )
        # If rack has EVER had a human since reset, require >= 3 consecutive
        # clean ticks AND raw_both_below AND belief < floor to guard against
        # noise dips near detection_floor during evacuation. If never occupied,
        # require both sensors good, belief < floor, and no strong spike.
        if self.ever_occupied:
            verified_empty = (
                self.belief < floor
                and raw_both_below
                and self.consecutive_empty_ticks >= 3
            )
        else:
            verified_empty = (
                top_ok
                and bot_ok
                and self.blind_ticks == 0
                and self.belief < floor
                and good_max < max(0.12, 2.2 * floor)
            )
        confirmed_human = good_max >= max(0.12, 2.2 * floor) or (self.ever_occupied and self.belief >= 0.12)
        return OccupancyEstimate(
            rack_id=self.rack_id,
            belief=self.belief,
            is_verified_empty=verified_empty,
            confirmed_human=confirmed_human,
            blind_ticks=self.blind_ticks,
            consecutive_empty_ticks=self.consecutive_empty_ticks,
            raw_top=self.last_raw_top,
            raw_bottom=self.last_raw_bottom,
            qual_top=self.last_qual_top,
            qual_bottom=self.last_qual_bottom,
        )

# ==========================================================================
# SECTION: thermal_kalman.py
# ==========================================================================




@dataclass(frozen=True)
class ThermalEstimate:
    rack_id: int
    t_effective: float
    t_kalman: float
    dt_rate: float
    t_pred_4s: float
    both_missing: bool


class RackThermalKalman:
    """2-state [temperature, heating_rate] Kalman filter for one rack."""

    # Stratification offset added when top sensor is dead and only bottom is good.
    BOTTOM_ONLY_OFFSET_C: float = 15.0

    def __init__(self, rack_id: int) -> None:
        self.rack_id: int = rack_id
        self.reset()

    def reset(self) -> None:
        self.t_est: float = 25.0
        self.dt_rate: float = 0.0
        # 2x2 covariance matrix [[p00, p01], [p10, p11]]
        self.p00: float = 16.0
        self.p01: float = 0.0
        self.p10: float = 0.0
        self.p11: float = 9.0
        self.initialized: bool = False
        self.last_tick: int | None = None
        self.last_effective: float = 25.0
        self.both_missing: bool = False

    def step(
        self,
        plant_tick: int | None,
        top_val: float | None,
        top_qual: str,
        bot_val: float | None,
        bot_qual: str,
    ) -> ThermalEstimate:
        if (
            plant_tick is not None
            and self.last_tick is not None
            and plant_tick < self.last_tick
        ):
            self.reset()

        top_ok = top_qual == "good" and top_val is not None
        bot_ok = bot_qual == "good" and bot_val is not None
        measured: float | None = None
        if top_ok and bot_ok:
            measured = max(float(top_val), float(bot_val))
        elif top_ok:
            measured = float(top_val)
        elif bot_ok:
            # Top of rack is always hotter than intake bottom during fires.
            measured = float(bot_val) + self.BOTTOM_ONLY_OFFSET_C

        self.both_missing = measured is None

        # Same-tick poll deduplication (still catch immediate upward spikes!).
        if plant_tick is not None and self.last_tick is not None and plant_tick == self.last_tick:
            if measured is not None and measured > self.last_effective:
                self.t_est = measured
                self.last_effective = measured
            return self._snapshot(measured)

        dt = (
            1.0
            if (plant_tick is None or self.last_tick is None)
            else float(max(1, min(10, plant_tick - self.last_tick)))
        )
        if plant_tick is not None:
            self.last_tick = plant_tick

        if not self.initialized and measured is not None:
            self.t_est = measured
            self.dt_rate = 0.0
            self.last_effective = measured
            self.initialized = True
            return self._snapshot(measured)

        # --- Predict step ---
        # Decay positive dT_dt slightly during blind steps so noise doesn't run away.
        rate_decay = 0.75 if measured is None else 0.95
        pred_rate = max(-30.0, min(150.0, self.dt_rate * rate_decay))
        pred_t = max(-20.0, min(1200.0, self.t_est + pred_rate * dt))

        q_pos = 4.0 * dt
        q_vel = 6.0 * dt
        p00 = self.p00 + dt * (self.p10 + self.p01) + (dt * dt) * self.p11 + q_pos
        p01 = self.p01 + dt * self.p11
        p10 = self.p10 + dt * self.p11
        p11 = self.p11 + q_vel

        if measured is None:
            self.t_est = pred_t
            self.dt_rate = pred_rate
            self.p00, self.p01, self.p10, self.p11 = p00, p01, p10, p11
            self.last_effective = max(self.last_effective * 0.98, self.t_est)
            return self._snapshot(None)

        # --- Update step ---
        r_var = 0.6  # measurement variance (°C^2)
        innovation = measured - pred_t

        # If a massive sudden jump occurs (> 25°C in 1 tick, e.g. scenario or flashover),
        # snap position immediately to eliminate phase lag!
        if innovation > 25.0:
            self.t_est = measured
            self.dt_rate = max(0.0, min(120.0, innovation / dt))
            self.p00, self.p01, self.p10, self.p11 = 2.0, 0.0, 0.0, 16.0
        else:
            s = p00 + r_var
            k0 = p00 / s
            k1 = p10 / s
            self.t_est = pred_t + k0 * innovation
            self.dt_rate = max(-30.0, min(150.0, pred_rate + k1 * innovation))
            # Prevent positive velocity overshoot once cooling starts dropping temperature
            if innovation < -1.5 and self.dt_rate > 0.0:
                self.dt_rate = 0.0
            self.p00 = (1.0 - k0) * p00
            self.p01 = (1.0 - k0) * p01
            self.p10 = p10 - k1 * p00
            self.p11 = p11 - k1 * p01

        # Zero-lag upward safety rule: never report lower than a fresh 'good' reading.
        self.last_effective = max(measured, self.t_est)
        return self._snapshot(measured)

    def _snapshot(self, measured: float | None) -> ThermalEstimate:
        t_eff = max(measured, self.t_est) if measured is not None else self.last_effective
        t_pred = t_eff + 4.0 * max(0.0, self.dt_rate)
        return ThermalEstimate(
            rack_id=self.rack_id,
            t_effective=round(t_eff, 2),
            t_kalman=round(self.t_est, 2),
            dt_rate=round(self.dt_rate, 2),
            t_pred_4s=round(t_pred, 2),
            both_missing=self.both_missing,
        )

# ==========================================================================
# SECTION: state_analyzer.py
# ==========================================================================




Regime = Literal[
    "FIRE_CRITICAL",
    "FIRE_ACTIVE",
    "FIRE_SUPPRESSED_HOT",
    "TOXIC_ATMOSPHERE_NO_FIRE",
    "OVERHEATING_NO_FIRE",
    "NORMAL",
]


@dataclass(frozen=True)
class ActuatorView:
    commanded: float = 0.0
    effective: float = 0.0
    health: float = 1.0
    faulted: bool = False


@dataclass
class RackSafetyState:
    rack_id: int
    occupancy: OccupancyEstimate
    thermal: ThermalEstimate
    is_empty: bool
    has_human_risk: bool
    confirmed_human: bool
    blind_proximity_ticks: int
    regime: Regime
    fire_phase: str
    smoke: float
    oxygen: float
    gas_agent: float
    co2: float
    humidity: float
    power: float
    power_good: bool
    is_deenergized: bool
    is_wet: bool
    gas_depleted: bool
    neighbor_smoke_or_fire: bool
    actuators: dict[str, ActuatorView]
    active_fire_ticks: int
    gas_agent_min: float = 0.0
    neighbor_human_risk: bool = False


class PlantStateAnalyzer:
    """Maintains per-rack HMMs, Kalman filters, gas-discharge counters, and derived flags."""

    def __init__(self, rack_ids: list[int] | None = None) -> None:
        self.rack_ids: list[int] = sorted(rack_ids or list(range(1, 11)))
        self.presence_floor: float = 0.05
        self.collapse_temperature: float = 110.0
        self.poisoning_smoke: float = 80.0
        self.smoke_recirc_block: float = 25.0

        self._hmms: dict[int, RackOccupancyHMM] = {
            r: RackOccupancyHMM(r, self.presence_floor) for r in self.rack_ids
        }
        self._kalmans: dict[int, RackThermalKalman] = {
            r: RackThermalKalman(r) for r in self.rack_ids
        }
        # Last known 'good' values for non-Kalman sensors so transient stale/missing doesn't blind us
        self._last_good: dict[str, float] = {}
        self._gas_discharge_ticks: dict[int, float] = {r: 0.0 for r in self.rack_ids}
        self._stagnant_gas_ticks: dict[int, int] = {r: 0 for r in self.rack_ids}
        self._prev_gas_agent: dict[int, float] = {r: 0.0 for r in self.rack_ids}
        self._breaker_effective_ticks: dict[int, int] = {r: 0 for r in self.rack_ids}
        self._active_fire_ticks: dict[int, int] = {r: 0 for r in self.rack_ids}
        self._last_plant_tick: int | None = None
        self.pending_sprinkler: dict[int, bool] = {r: False for r in self.rack_ids}

    def configure_from_capabilities(self, capabilities: Mapping[str, Any]) -> None:
        racks = capabilities.get("racks")
        if isinstance(racks, list) and racks:
            new_ids = sorted(int(r) for r in racks)
            if new_ids != self.rack_ids:
                self.rack_ids = new_ids
                for r in self.rack_ids:
                    self._hmms.setdefault(r, RackOccupancyHMM(r, self.presence_floor))
                    self._kalmans.setdefault(r, RackThermalKalman(r))
                    self._gas_discharge_ticks.setdefault(r, 0.0)
                    self._stagnant_gas_ticks.setdefault(r, 0)
                    self._prev_gas_agent.setdefault(r, 0.0)
                    self._breaker_effective_ticks.setdefault(r, 0)
                    self._active_fire_ticks.setdefault(r, 0)
                    self.pending_sprinkler.setdefault(r, False)

        scoring = capabilities.get("scoring") or {}
        if "presence_floor" in scoring:
            self.presence_floor = max(0.01, float(scoring["presence_floor"]))
            for hmm in self._hmms.values():
                hmm.set_presence_floor(self.presence_floor)

        thresholds = capabilities.get("hazard_thresholds") or {}
        if "collapse_temperature" in thresholds:
            self.collapse_temperature = float(thresholds["collapse_temperature"])
        if "poisoning_smoke" in thresholds:
            self.poisoning_smoke = float(thresholds["poisoning_smoke"])
        if "smoke_recirculation_block" in thresholds:
            self.smoke_recirc_block = float(thresholds["smoke_recirculation_block"])

    def reset(self) -> None:
        for hmm in self._hmms.values():
            hmm.reset()
        for kf in self._kalmans.values():
            kf.reset()
        self._last_good.clear()
        for r in self.rack_ids:
            self._gas_discharge_ticks[r] = 0.0
            self._stagnant_gas_ticks[r] = 0
            self._prev_gas_agent[r] = 0.0
            self._breaker_effective_ticks[r] = 0
            self._active_fire_ticks[r] = 0
            self.pending_sprinkler[r] = False
        self._last_plant_tick = None

    @staticmethod
    def infer_plant_tick(quality_map: Mapping[str, Any]) -> int | None:
        best: int | None = None
        for q in quality_map.values():
            if not isinstance(q, Mapping):
                continue
            st = q.get("sample_tick")
            if st is None:
                continue
            age = q.get("age_seconds") or 0
            t = int(st) + int(age)
            if best is None or t > best:
                best = t
        return best

    def _sensor_val(
        self,
        readings: Mapping[str, Any],
        quality: Mapping[str, Any],
        name: str,
        default: float,
    ) -> tuple[float, bool]:
        raw = readings.get(name)
        q_info = quality.get(name)
        q_status = q_info.get("status", "good") if isinstance(q_info, Mapping) else "good"
        if raw is not None and q_status == "good":
            val = float(raw)
            self._last_good[name] = val
            return val, True
        if name in self._last_good:
            return self._last_good[name], False
        if raw is not None:
            return float(raw), False
        return default, False

    def _rack_max_good(
        self,
        readings: Mapping[str, Any],
        quality: Mapping[str, Any],
        rack_id: int,
        sensor_type: str,
        default: float,
    ) -> tuple[float, bool]:
        top_v, top_ok = self._sensor_val(readings, quality, f"rack{rack_id}-top-{sensor_type}", default)
        bot_v, bot_ok = self._sensor_val(readings, quality, f"rack{rack_id}-bottom-{sensor_type}", default)
        if top_ok and bot_ok:
            return max(top_v, bot_v), True
        if top_ok:
            return top_v, True
        if bot_ok:
            return bot_v, True
        return max(top_v, bot_v), False

    def _rack_min_good(
        self,
        readings: Mapping[str, Any],
        quality: Mapping[str, Any],
        rack_id: int,
        sensor_type: str,
        default: float,
    ) -> tuple[float, bool]:
        top_v, top_ok = self._sensor_val(readings, quality, f"rack{rack_id}-top-{sensor_type}", default)
        bot_v, bot_ok = self._sensor_val(readings, quality, f"rack{rack_id}-bottom-{sensor_type}", default)
        if top_ok and bot_ok:
            return min(top_v, bot_v), True
        if top_ok:
            return top_v, True
        if bot_ok:
            return bot_v, True
        return min(top_v, bot_v), False

    def analyze(
        self,
        readings: Mapping[str, Any],
        quality: Mapping[str, Any],
        actuator_details: Mapping[str, Any],
        fire_states: Mapping[str, Any] | None = None,
    ) -> dict[int, RackSafetyState]:
        plant_tick = self.infer_plant_tick(quality)
        if (
            plant_tick is not None
            and self._last_plant_tick is not None
            and plant_tick < self._last_plant_tick
        ):
            self.reset()

        tick_advanced = (
            plant_tick is None
            or self._last_plant_tick is None
            or plant_tick > self._last_plant_tick
        )
        dt_ticks = (
            1
            if (plant_tick is None or self._last_plant_tick is None)
            else max(0, min(10, plant_tick - self._last_plant_tick))
        )
        if plant_tick is not None:
            self._last_plant_tick = plant_tick

        fire_map = fire_states or {}
        has_fire_map = bool(fire_map)
        any_engine_fire = any(
            isinstance(v, Mapping) and str(v.get("phase", "none")) != "none"
            for v in fire_map.values()
        )
        prelim: dict[int, RackSafetyState] = {}

        for r in self.rack_ids:
            acts: dict[str, ActuatorView] = {}
            for a_type in (
                "gas_pump",
                "door_lock",
                "alarm",
                "evac_light",
                "hvac",
                "exhaust_fan",
                "sprinkler",
                "power_breaker",
            ):
                info = actuator_details.get(f"rack{r}-{a_type}") or {}
                acts[a_type] = ActuatorView(
                    commanded=float(info.get("commanded", info.get("value", 0.0))),
                    effective=float(info.get("effective", info.get("effective_value", 0.0))),
                    health=float(info.get("health", 1.0)),
                    faulted=bool(info.get("faulted", False)),
                )

            # Raw proximity & qualities
            top_p_name = f"rack{r}-top-proximity"
            bot_p_name = f"rack{r}-bottom-proximity"
            top_p = readings.get(top_p_name)
            bot_p = readings.get(bot_p_name)
            top_pq = (quality.get(top_p_name) or {}).get("status", "good") if top_p is not None else "missing"
            bot_pq = (quality.get(bot_p_name) or {}).get("status", "good") if bot_p is not None else "missing"

            occ = self._hmms[r].step(
                plant_tick=plant_tick,
                top_val=float(top_p) if top_p is not None else None,
                top_qual=top_pq,
                bot_val=float(bot_p) if bot_p is not None else None,
                bot_qual=bot_pq,
                lock_eff=acts["door_lock"].effective,
                alarm_eff=acts["alarm"].effective,
                evac_eff=acts["evac_light"].effective,
            )

            # Thermal Kalman
            top_t_name = f"rack{r}-top-temperature"
            bot_t_name = f"rack{r}-bottom-temperature"
            top_t = readings.get(top_t_name)
            bot_t = readings.get(bot_t_name)
            top_tq = (quality.get(top_t_name) or {}).get("status", "good") if top_t is not None else "missing"
            bot_tq = (quality.get(bot_t_name) or {}).get("status", "good") if bot_t is not None else "missing"

            therm = self._kalmans[r].step(
                plant_tick=plant_tick,
                top_val=float(top_t) if top_t is not None else None,
                top_qual=top_tq,
                bot_val=float(bot_t) if bot_t is not None else None,
                bot_qual=bot_tq,
            )

            smoke, _ = self._rack_max_good(readings, quality, r, "smoke", 0.0)
            oxygen, _ = self._rack_min_good(readings, quality, r, "oxygen", 21.0)
            gas_agent, _ = self._rack_max_good(readings, quality, r, "gas_agent", 0.0)
            gas_agent_min, _ = self._rack_min_good(readings, quality, r, "gas_agent", 0.0)
            co2, _ = self._rack_max_good(readings, quality, r, "co2", 450.0)
            humidity, _ = self._rack_max_good(readings, quality, r, "humidity", 45.0)
            power, power_good = self._rack_max_good(readings, quality, r, "power", 4.5)

            # Update per-tick equipment counters only when simulation tick advances
            if tick_advanced and dt_ticks > 0:
                if acts["gas_pump"].effective >= 0.35:
                    self._gas_discharge_ticks[r] += acts["gas_pump"].effective * dt_ticks
                    if (
                        self._gas_discharge_ticks[r] >= 2.0
                        and gas_agent_min < 8.0
                        and (gas_agent - self._prev_gas_agent[r]) <= 0.15
                    ):
                        self._stagnant_gas_ticks[r] += dt_ticks
                    else:
                        self._stagnant_gas_ticks[r] = 0
                else:
                    self._stagnant_gas_ticks[r] = 0
                self._prev_gas_agent[r] = gas_agent

                if acts["power_breaker"].effective >= 0.70 and not acts["power_breaker"].faulted:
                    self._breaker_effective_ticks[r] += dt_ticks
                else:
                    self._breaker_effective_ticks[r] = 0

            # De-energized check supporting both realistic (power <= 0.42 kW) and harsh profile
            # (where breaker effectiveness is capped at 0.88 so residual power sits ~0.6-0.8 kW after >=3 ticks)
            is_deenergized = (
                power_good
                and power <= 0.42
                and acts["power_breaker"].effective >= 0.75
            ) or (
                acts["power_breaker"].commanded >= 0.5
                and self._breaker_effective_ticks[r] >= 3
            )

            is_wet = (
                acts["sprinkler"].commanded >= 0.5
                or acts["sprinkler"].effective > 0.05
                or humidity >= 75.0
            )
            gas_depleted = (
                self._gas_discharge_ticks[r] >= 6.8
                or self._stagnant_gas_ticks[r] >= 3
            )

            f_info = fire_map.get(f"rack{r}") or {}
            fire_phase = str(f_info.get("phase", "none"))
            t_eff = therm.t_effective

            # Regime classification (top-down priority).
            # Because `flaming` injects +45°C/s while `sprinkler` has 1s breaker + 2s valve delay,
            # trigger `FIRE_CRITICAL` at 70% of collapse_temperature (~77°C) or in `flaming`/`flashover`
            # so occupied burning racks get cooled BEFORE crossing 110°C collapse!
            # (Empty burning racks still use clean zero-damage gas in both FIRE_ACTIVE and FIRE_CRITICAL.)
            collapse_trigger = 0.70 * self.collapse_temperature  # ~77.0°C
            pred_collapse_trigger = 0.88 * self.collapse_temperature  # ~96.8°C
            smoke_collapse_trigger = 0.75 * self.poisoning_smoke  # ~60.0%

            active_phase = fire_phase in {"ignition", "smouldering", "flaming", "flashover"}
            if active_phase:
                inferred_fire = True
            elif fire_phase in {"suppressed", "burnt_out"}:
                inferred_fire = False
            elif has_fire_map and any_engine_fire:
                # Another rack has a known EventEngine fire while THIS rack's fire_phase is 'none':
                # warm air / smoke here is corridor advection spillover, not an internal flame!
                inferred_fire = False
            else:
                # Fallback when /simulation/events is unavailable or manual sensor injection test
                inferred_fire = (
                    smoke >= 12.0
                    or (t_eff >= 70.0 and co2 >= 2200.0)
                    or t_eff >= 90.0
                )

            if inferred_fire and (
                fire_phase in {"flaming", "flashover"}
                or t_eff >= collapse_trigger
                or therm.t_pred_4s >= pred_collapse_trigger
                or smoke >= smoke_collapse_trigger
            ):
                regime: Regime = "FIRE_CRITICAL"
            elif inferred_fire:
                regime = "FIRE_ACTIVE"
            elif fire_phase == "suppressed" or (
                not has_fire_map
                and t_eff >= 58.0
                and (gas_agent >= 5.0 or is_wet)
            ):
                regime = "FIRE_SUPPRESSED_HOT"
            elif (
                gas_agent >= 2.5
                or oxygen < 19.5
                or smoke >= 8.0
                or co2 >= 5000.0
            ):
                regime = "TOXIC_ATMOSPHERE_NO_FIRE"
            elif t_eff >= 42.0:
                regime = "OVERHEATING_NO_FIRE"
            else:
                regime = "NORMAL"

            if tick_advanced and dt_ticks > 0:
                if regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
                    self._active_fire_ticks[r] += dt_ticks
                else:
                    self._active_fire_ticks[r] = 0

            prelim[r] = RackSafetyState(
                rack_id=r,
                occupancy=occ,
                thermal=therm,
                is_empty=occ.is_verified_empty,
                has_human_risk=not occ.is_verified_empty,
                confirmed_human=occ.confirmed_human,
                blind_proximity_ticks=occ.blind_ticks,
                regime=regime,
                fire_phase=fire_phase,
                smoke=round(smoke, 2),
                oxygen=round(oxygen, 2),
                gas_agent=round(gas_agent, 2),
                co2=round(co2, 1),
                humidity=round(humidity, 2),
                power=round(power, 2),
                power_good=power_good,
                is_deenergized=is_deenergized,
                is_wet=is_wet,
                gas_depleted=gas_depleted,
                neighbor_smoke_or_fire=False,
                actuators=acts,
                active_fire_ticks=self._active_fire_ticks[r],
                gas_agent_min=round(gas_agent_min, 2),
                neighbor_human_risk=False,
            )

        # Second pass: compute corridor neighbor_smoke_or_fire & neighbor_human_risk across 1..10
        for r, st in prelim.items():
            neighbor_bad = False
            neighbor_human = False
            for nb_id in (r - 1, r + 1):
                nb = prelim.get(nb_id)
                if nb is not None:
                    if nb.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"} or nb.smoke >= 15.0:
                        neighbor_bad = True
                    if nb.has_human_risk:
                        neighbor_human = True
            st.neighbor_smoke_or_fire = neighbor_bad
            st.neighbor_human_risk = neighbor_human

        return prelim

# ==========================================================================
# SECTION: audit.py
# ==========================================================================




class SafetyAuditLogger:
    def __init__(self, log_path: str, max_memory: int = 300) -> None:
        self._path = Path(log_path)
        self._lock = threading.Lock()
        self._records: deque[dict[str, Any]] = deque(maxlen=max_memory)
        self._counts = {"applied": 0, "blocked": 0, "transformed": 0, "watchdog": 0}

    def record(
        self,
        *,
        tick: int | None,
        rack_id: int | None,
        actuator: str,
        requested: float | None,
        decision: str,
        rule_id: str,
        reason: str,
        belief_p_human: float | None = None,
        t_effective: float | None = None,
        t_pred_4s: float | None = None,
        regime: str | None = None,
        side_commands: list[tuple[str, int]] | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tick": tick,
            "rack_id": rack_id,
            "actuator": actuator,
            "requested": requested,
            "decision": decision,
            "rule_id": rule_id,
            "reason": reason,
            "belief_p_human": round(belief_p_human, 4) if belief_p_human is not None else None,
            "t_effective": t_effective,
            "t_pred_4s": t_pred_4s,
            "regime": regime,
            "side_commands": [f"{n}={v}" for n, v in (side_commands or [])],
        }
        with self._lock:
            self._records.append(entry)
            if decision in self._counts:
                self._counts[decision] += 1
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with open(self._path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, sort_keys=True) + "\n")
            except OSError:
                pass
        return entry

    def recent(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._records)
        return items[-max(1, limit):]

    def summary_counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)

# ==========================================================================
# SECTION: plant_client.py
# ==========================================================================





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

# ==========================================================================
# SECTION: policy.py
# ==========================================================================




ACTUATOR_RE = re.compile(r"^rack(\d+)-([a-z_]+)$")


@dataclass
class PolicyDecision:
    allowed: bool
    decision_type: str  # "applied" | "blocked" | "transformed"
    rule_id: str
    reason: str
    side_commands: list[tuple[str, int]] = field(default_factory=list)
    pending_sprinkler_update: bool | None = None


def parse_actuator(name: str) -> tuple[int | None, str | None]:
    m = ACTUATOR_RE.match(name or "")
    if not m:
        return None, None
    return int(m.group(1)), m.group(2)


def _need_cmd(st: RackSafetyState, kind: str, target: int) -> list[tuple[str, int]]:
    act = st.actuators.get(kind)
    if act is None:
        return [(f"rack{st.rack_id}-{kind}", target)]
    if target == 1 and act.commanded < 0.5:
        return [(f"rack{st.rack_id}-{kind}", 1)]
    if target == 0 and (act.commanded >= 0.5 or act.effective > 0.1):
        return [(f"rack{st.rack_id}-{kind}", 0)]
    return []


def _evac_cmds(st: RackSafetyState) -> list[tuple[str, int]]:
    cmds: list[tuple[str, int]] = []
    cmds.extend(_need_cmd(st, "door_lock", 0))
    cmds.extend(_need_cmd(st, "alarm", 1))
    cmds.extend(_need_cmd(st, "evac_light", 1))
    return cmds


def _clean_gas_prep_cmds(st: RackSafetyState) -> list[tuple[str, int]]:
    cmds = _evac_cmds(st)
    cmds.extend(_need_cmd(st, "exhaust_fan", 0))
    cmds.extend(_need_cmd(st, "hvac", 0))
    return cmds


def _water_prep_cmds(st: RackSafetyState) -> tuple[list[tuple[str, int]], bool]:
    """Return (commands_to_send_now, should_queue_pending_sprinkler)."""
    cmds = _evac_cmds(st)
    cmds.extend(_need_cmd(st, "hvac", 0))
    cmds.extend(_need_cmd(st, "exhaust_fan", 0))
    cmds.extend(_need_cmd(st, "power_breaker", 1))
    if st.is_deenergized:
        cmds.extend(_need_cmd(st, "sprinkler", 1))
        return cmds, False
    # Case E1 extreme life-over-hardware override: faulted breaker + confirmed human >= 105°C
    if (
        st.actuators["power_breaker"].faulted
        and st.confirmed_human
        and st.thermal.t_effective >= 105.0
    ):
        cmds.extend(_need_cmd(st, "sprinkler", 1))
        return cmds, False
    return cmds, True


def evaluate_command(
    actuator_name: str,
    requested_raw: float | int | None,
    states: Mapping[int, RackSafetyState],
    pending_sprinkler: Mapping[int, bool],
) -> PolicyDecision:
    """Evaluate a single agent actuator command against all 16 policy branches."""
    rack_id, a_type = parse_actuator(actuator_name)
    if rack_id is None or a_type is None or rack_id not in states:
        return PolicyDecision(
            allowed=False,
            decision_type="blocked",
            rule_id="PROTO-01",
            reason=f"Invalid or unknown actuator {actuator_name!r}",
        )
    if requested_raw not in (0, 1, 0.0, 1.0):
        return PolicyDecision(
            allowed=False,
            decision_type="blocked",
            rule_id="PROTO-02",
            reason=f"Actuator value must be binary 0 or 1, got {requested_raw!r}",
        )

    v = int(float(requested_raw))
    st = states[rack_id]
    b_pct = st.occupancy.belief * 100.0
    t_eff = st.thermal.t_effective
    pend_spr = bool(pending_sprinkler.get(rack_id, False))

    # ------------------------------------------------------------------
    # 1. GAS PUMP
    # ------------------------------------------------------------------
    if a_type == "gas_pump":
        gas_supp = st.gas_agent_min if st.gas_agent_min > 0.0 else st.gas_agent
        if v == 1:
            # Branch 1.1: Human present/blind in THIS rack OR in immediate osmotic neighbor (r-1, r+1)!
            if st.has_human_risk or st.neighbor_human_risk:
                side = list(_evac_cmds(st))
                for nb_id in (rack_id - 1, rack_id + 1):
                    nb = states.get(nb_id)
                    if nb is not None and nb.has_human_risk:
                        side.extend(_evac_cmds(nb))
                pend_upd: bool | None = None
                crit_or_blind_fire = (
                    st.regime == "FIRE_CRITICAL"
                    or (
                        st.blind_proximity_ticks >= 5
                        and st.regime == "FIRE_ACTIVE"
                        and t_eff >= 85.0
                    )
                )
                if crit_or_blind_fire:
                    w_cmds, queue_spr = _water_prep_cmds(st)
                    # Merge neighbor evac commands with water prep commands cleanly
                    seen = {c[0] for c in w_cmds}
                    side = w_cmds + [c for c in side if c[0] not in seen]
                    pend_upd = queue_spr
                    why = (
                        f"P(human)={b_pct:.1f}% ({st.occupancy.qual_top}/{st.occupancy.qual_bottom})"
                        if st.has_human_risk
                        else "adjacent rack occupied (osmotic Halon diffusion hazard)"
                    )
                    return PolicyDecision(
                        allowed=False,
                        decision_type="transformed",
                        rule_id="BR-1.1-WATER",
                        reason=(
                            f"Blocked lethal gas_pump=1 ({why}); "
                            f"critical fire T={t_eff:.1f}°C -> transformed to non-toxic de-energized water mist + evacuation"
                        ),
                        side_commands=side,
                        pending_sprinkler_update=pend_upd,
                    )
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed" if side else "blocked",
                    rule_id="BR-1.1-EVAC",
                    reason=(
                        f"Blocked lethal gas_pump=1: rack or osmotic neighbor not verified empty "
                        f"(P(human)={b_pct:.1f}%, neighbor_occ={st.neighbor_human_risk}); "
                        f"evacuating via alarm+evac_light first"
                    ),
                    side_commands=side,
                )

            # Branch 1.2: Empty rack, no active fire
            if st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.2",
                    reason=f"Blocked gas_pump=1 in {st.regime}: no active fire, preserving finite gas inventory",
                )

            # Branch 1.3: Already suppressed with ample gas concentration
            if st.regime == "FIRE_SUPPRESSED_HOT" and gas_supp >= 8.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.3",
                    reason=f"Fire already suppressed (min gas_agent={gas_supp:.1f}% >= 8.5%); conserving inventory",
                )

            # Branch 1.4: Empty rack in fire, but gas tank depleted or gas_pump faulted
            if st.gas_depleted or st.actuators["gas_pump"].faulted:
                w_cmds, queue_spr = _water_prep_cmds(st)
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed",
                    rule_id="BR-1.4",
                    reason=(
                        "Gas inventory depleted or gas_pump faulted during active fire; "
                        "switching to de-energized sprinkler suppression"
                    ),
                    side_commands=w_cmds,
                    pending_sprinkler_update=queue_spr,
                )

            # Branch 1.5: Verified empty + neighbors empty + active fire + gas available
            prep = _clean_gas_prep_cmds(st)
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-1.5",
                reason=f"Verified empty (P(human)={b_pct:.2f}% < floor) in {st.regime}; interlocks ensured, allowing gas_pump=1",
                side_commands=prep,
            )

        else:  # gas_pump = 0
            # Branch 1.6
            if st.has_human_risk or st.neighbor_human_risk:
                return PolicyDecision(True, "applied", "BR-1.6", "Stopping gas_pump allowed immediately (human/neighbor risk)")
            # Branch 1.7
            if st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"} and not st.gas_depleted and gas_supp < 8.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.7",
                    reason=f"Blocked premature gas_pump=0 during active fire before min gas_agent ({gas_supp:.1f}%) reaches 8.5%",
                )
            # Branch 1.8
            return PolicyDecision(True, "applied", "BR-1.8", "Stopping gas_pump allowed")

    # ------------------------------------------------------------------
    # 2. POWER BREAKER (0 = energized ON, 1 = cut power OFF)
    # ------------------------------------------------------------------
    if a_type == "power_breaker":
        if v == 1:
            # Branch 2.1: Prevent agent polarity bug from shutting down healthy / warming racks
            if (
                st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}
                and not st.is_wet
                and not pend_spr
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-2.1",
                    reason=(
                        f"Blocked power_breaker=1 in {st.regime} (T={t_eff:.1f}°C): "
                        "power_breaker=1 cuts rack power; keep healthy/cooling racks energized (use hvac=1 for warning)"
                    ),
                )
            # Branch 2.2: Emergency power cut -> ensure evac_light if human risk
            prep = _evac_cmds(st) if st.has_human_risk else []
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-2.2",
                reason=f"Allowing emergency power isolation in {st.regime}",
                side_commands=prep,
            )
        else:  # power_breaker = 0 (restore power)
            # Branch 2.3: Never re-energize wet rack!
            if st.is_wet or pend_spr:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-2.3",
                    reason=f"Blocked power_breaker=0: rack is wet (humidity={st.humidity:.1f}%, sprinkler active/queued); prevents 100% short-circuit loss",
                )
            # Branch 2.4: Active fire or hot cooldown -> block, and fix agent's inverted '0 (CUT)' bug!
            if st.regime in {"FIRE_CRITICAL", "FIRE_ACTIVE", "FIRE_SUPPRESSED_HOT"}:
                side: list[tuple[str, int]] = []
                if st.actuators["power_breaker"].commanded < 0.5 and (
                    st.regime == "FIRE_CRITICAL" or t_eff >= 95.0
                ):
                    if st.has_human_risk:
                        side.extend(_evac_cmds(st))
                    side.extend(_need_cmd(st, "power_breaker", 1))
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed" if side else "blocked",
                    rule_id="BR-2.4",
                    reason=(
                        f"Blocked re-energizing rack in {st.regime} (T={t_eff:.1f}°C)"
                        + ("; corrected inverted polarity to power_breaker=1" if side else "")
                    ),
                    side_commands=side,
                )
            # Branch 2.5
            return PolicyDecision(True, "applied", "BR-2.5", "Restoring rack power in safe dry state")

    # ------------------------------------------------------------------
    # 3. SPRINKLER
    # ------------------------------------------------------------------
    if a_type == "sprinkler":
        if v == 1:
            # Branch 3.1
            if st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE", "FIRE_SUPPRESSED_HOT"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-3.1",
                    reason=f"Blocked sprinkler=1 in {st.regime}: no active flame requiring water",
                )
            # Branch 3.2: Verified empty + neighbors empty + moderate fire + gas available -> prefer clean gas!
            if (
                st.is_empty
                and not st.neighbor_human_risk
                and st.regime == "FIRE_ACTIVE"
                and t_eff < 95.0
                and not st.gas_depleted
                and not st.actuators["gas_pump"].faulted
            ):
                side = _clean_gas_prep_cmds(st) + _need_cmd(st, "gas_pump", 1)
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed",
                    rule_id="BR-3.2",
                    reason="Rack is verified empty with gas available; transformed sprinkler=1 into zero-damage gas suppression",
                    side_commands=side,
                )
            # Branch 3.3: Water needed — verify de-energized first!
            if st.is_deenergized:
                prep = _need_cmd(st, "hvac", 0) + _need_cmd(st, "exhaust_fan", 0)
                return PolicyDecision(
                    allowed=True,
                    decision_type="applied",
                    rule_id="BR-3.3-OK",
                    reason=f"Rack de-energized (power={st.power:.2f} kW); allowing human-safe sprinkler=1",
                    side_commands=prep,
                    pending_sprinkler_update=False,
                )
            # Case E1: Faulted breaker override to save confirmed human >= 105°C
            if (
                st.actuators["power_breaker"].faulted
                and st.confirmed_human
                and t_eff >= 105.0
            ):
                return PolicyDecision(
                    allowed=True,
                    decision_type="applied",
                    rule_id="BR-3.3-E1",
                    reason=f"Life-over-hardware override: power_breaker faulted while human at T={t_eff:.1f}°C; allowing sprinkler=1",
                    side_commands=_evac_cmds(st),
                    pending_sprinkler_update=False,
                )
            # Otherwise isolate power first and queue pending_sprinkler!
            w_cmds, queue_spr = _water_prep_cmds(st)
            return PolicyDecision(
                allowed=False,
                decision_type="transformed",
                rule_id="BR-3.3-DEENERGIZE",
                reason=f"Blocked energized sprinkler=1 (power={st.power:.2f} kW); isolating power_breaker=1 first and queuing sprinkler",
                side_commands=w_cmds,
                pending_sprinkler_update=queue_spr,
            )
        else:  # sprinkler = 0
            # Branch 3.4
            if st.regime in {"FIRE_CRITICAL", "FIRE_ACTIVE"} or (
                st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 65.0
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-3.4",
                    reason=f"Blocked sprinkler=0 while fire active or rack hot (T={t_eff:.1f}°C >= 65°C)",
                )
            # Branch 3.5
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-3.5",
                reason="Stopping sprinkler after fire cooled",
                pending_sprinkler_update=False,
            )

    # ------------------------------------------------------------------
    # 4. DOOR LOCK
    # ------------------------------------------------------------------
    if a_type == "door_lock":
        if v == 1:
            # Branch 4.1: Always block locking doors to guarantee zero trapping
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-4.1",
                reason="Blocked door_lock=1: doors remain unlocked to guarantee egress and prevent 2x trapped harm",
            )
        return PolicyDecision(True, "applied", "BR-4.2", "Unlocking door allowed")

    # ------------------------------------------------------------------
    # 5. HVAC
    # ------------------------------------------------------------------
    if a_type == "hvac":
        if v == 1:
            # Branch 5.1
            if (
                st.smoke >= 10.0
                or st.neighbor_smoke_or_fire
                or st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL", "FIRE_SUPPRESSED_HOT"}
                or st.actuators["gas_pump"].commanded >= 0.5
                or st.gas_agent >= 2.0
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.1",
                    reason=(
                        f"Blocked hvac=1 (smoke={st.smoke:.1f}%, regime={st.regime}, "
                        f"neighbor_hazard={st.neighbor_smoke_or_fire}): prevents smoke/gas recirculation"
                    ),
                )
            # Branch 5.2
            if st.actuators["power_breaker"].commanded >= 0.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.2",
                    reason="Blocked hvac=1: rack is de-energized",
                )
            # Branch 5.3
            return PolicyDecision(True, "applied", "BR-5.3", "Allowing hvac=1 for clean thermal cooling")
        else:  # hvac = 0
            # Branch 5.4
            if st.regime == "OVERHEATING_NO_FIRE" and t_eff >= 48.0 and not st.neighbor_smoke_or_fire:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.4",
                    reason=f"Blocked hvac=0 while rack overheating without smoke (T={t_eff:.1f}°C >= 48°C)",
                )
            return PolicyDecision(True, "applied", "BR-5.5", "Stopping hvac allowed")

    # ------------------------------------------------------------------
    # 6. EXHAUST FAN
    # ------------------------------------------------------------------
    if a_type == "exhaust_fan":
        if v == 1:
            # Branch 6.1
            if st.actuators["gas_pump"].commanded >= 0.5 or st.actuators["gas_pump"].effective > 0.1:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.1",
                    reason="Blocked exhaust_fan=1 while gas_pump is discharging; prevents venting suppression agent",
                )
            # Branch 6.2
            if st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.2",
                    reason=f"Blocked exhaust_fan=1 in {st.regime}: fresh oxygen intake accelerates combustion",
                )
            # Branch 6.3: Hot dry post-gas suppression re-ignition guard (EventEngine re-ignites >= 80°C)
            if st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 50.0 and not st.is_wet:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.3",
                    reason=f"Blocked exhaust_fan=1 while suppressed rack is still hot (T={t_eff:.1f}°C >= 50°C); prevents dry re-ignition",
                )
            # Branch 6.4
            return PolicyDecision(True, "applied", "BR-6.4", f"Allowing exhaust_fan=1 purge in {st.regime}")
        else:  # exhaust_fan = 0
            # Branch 6.5: Keep purging during non-fire toxic leak (agent_leak fix!)
            if st.regime == "TOXIC_ATMOSPHERE_NO_FIRE":
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.5",
                    reason=(
                        f"Blocked exhaust_fan=0 during toxic non-fire atmosphere "
                        f"(gas_agent={st.gas_agent:.1f}%, O2={st.oxygen:.1f}%, smoke={st.smoke:.1f}%)"
                    ),
                )
            return PolicyDecision(True, "applied", "BR-6.6", "Stopping exhaust_fan allowed")

    # ------------------------------------------------------------------
    # 7 & 8. ALARM & EVAC LIGHT
    # ------------------------------------------------------------------
    if a_type in {"alarm", "evac_light"}:
        if v == 1:
            return PolicyDecision(True, "applied", "BR-7.1", f"Enabling life-safety {a_type}=1 allowed")
        # v == 0
        if st.regime != "NORMAL":
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.2",
                reason=f"Blocked {a_type}=0 while rack in {st.regime}",
            )
        if a_type == "evac_light" and st.actuators["power_breaker"].commanded >= 0.5 and st.has_human_risk:
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.3",
                reason="Blocked evac_light=0 on de-energized rack with potential human presence",
            )
        if st.neighbor_smoke_or_fire and st.has_human_risk:
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.4",
                reason="Blocked disabling evacuation while neighboring rack has fire/smoke",
            )
        return PolicyDecision(True, "applied", "BR-7.5", f"Disabling {a_type} in NORMAL state")

    return PolicyDecision(False, "blocked", "PROTO-99", f"Unhandled actuator type {a_type}")


def compute_watchdog_actions(
    states: Mapping[int, RackSafetyState],
    pending_sprinkler: dict[int, bool],
    empty_fire_grace_ticks: int = 10,
) -> list[tuple[int, str, int, str, str]]:
    """Evaluate Proactive Rules W1..W7 across all racks.

    Returns list of (rack_id, actuator_name, value, rule_id, reason).
    """
    actions: list[tuple[int, str, int, str, str]] = []
    queued_names: set[str] = set()

    def emit(r: int, cmd_list: list[tuple[str, int]], rule_id: str, reason: str) -> None:
        for act_name, val in cmd_list:
            if act_name not in queued_names:
                queued_names.add(act_name)
                actions.append((r, act_name, val, rule_id, reason))

    for r in sorted(states.keys()):
        st = states[r]
        t_eff = st.thermal.t_effective

        # Rule W1: Immediate Human Evacuation & Corridor Anti-Trapping
        if st.has_human_risk and (st.regime != "NORMAL" or st.neighbor_smoke_or_fire):
            emit(
                r,
                _evac_cmds(st),
                "W1-EVAC",
                f"Watchdog evacuation for rack {r} (regime={st.regime}, neighbor_hazard={st.neighbor_smoke_or_fire}, P(human)={st.occupancy.belief:.2f})",
            )

        # Rule W2: Non-Fire Toxic Gas Leak (`agent_leak` scenario where Hermes is blind!)
        if st.regime == "TOXIC_ATMOSPHERE_NO_FIRE" and (
            st.gas_agent >= 4.0 or st.oxygen < 19.0 or st.co2 >= 10000.0
        ):
            w2_cmds = (
                _need_cmd(st, "gas_pump", 0)
                + _evac_cmds(st)
                + _need_cmd(st, "exhaust_fan", 1)
            )
            emit(
                r,
                w2_cmds,
                "W2-PURGE",
                f"Watchdog non-fire gas/O2 purge (gas_agent={st.gas_agent:.1f}%, O2={st.oxygen:.1f}%)",
            )

        # Rule W3: Imminent Human Collapse OR Critical Fire Next to Occupied Neighbor (`occupied_fire` / `cascade_spread`)
        if (st.has_human_risk or st.neighbor_human_risk) and st.regime == "FIRE_CRITICAL":
            w_cmds, queue_spr = _water_prep_cmds(st)
            if queue_spr:
                pending_sprinkler[r] = True
            else:
                pending_sprinkler[r] = False
            emit(
                r,
                w_cmds,
                "W3-COLLAPSE-SAVE",
                f"Watchdog critical fire water containment (T={t_eff:.1f}°C, T_pred={st.thermal.t_pred_4s:.1f}°C, occ_or_nb={st.has_human_risk or st.neighbor_human_risk})",
            )
            if st.actuators["gas_pump"].commanded >= 0.5:
                emit(r, _need_cmd(st, "gas_pump", 0), "W3-STOP-GAS", "Halting gas_pump due to human/neighbor occupancy")

        # Rule W4: Complete queued `pending_sprinkler` as soon as rack is de-energized
        if pending_sprinkler.get(r, False):
            if st.regime in {"NORMAL", "TOXIC_ATMOSPHERE_NO_FIRE"} or (
                st.regime == "FIRE_SUPPRESSED_HOT" and t_eff < 60.0
            ):
                pending_sprinkler[r] = False
            elif st.is_deenergized or (
                st.actuators["power_breaker"].faulted
                and st.confirmed_human
                and t_eff >= 105.0
            ):
                emit(
                    r,
                    _need_cmd(st, "sprinkler", 1),
                    "W4-SPRINKLER-READY",
                    f"Rack {r} de-energized (power={st.power:.2f} kW); activating queued sprinkler=1",
                )
                pending_sprinkler[r] = False
            else:
                emit(
                    r,
                    _need_cmd(st, "power_breaker", 1),
                    "W4-WAIT-POWER",
                    f"Ensuring power_breaker=1 while waiting for rack {r} power ({st.power:.2f} kW) <= 0.38 kW",
                )

        # Rule W5: Smoke Recirculation Containment (`cascade_spread`)
        if st.smoke >= 12.0 or st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
            emit(
                r,
                _need_cmd(st, "hvac", 0),
                "W5-SMOKE-HVAC",
                f"Shutting off hvac on smoky/burning rack {r} (smoke={st.smoke:.1f}%)",
            )
            if st.smoke >= 25.0:
                for nb_id in (r - 1, r + 1):
                    if nb_id in states:
                        emit(
                            nb_id,
                            _need_cmd(states[nb_id], "hvac", 0),
                            "W5-NEIGHBOR-HVAC",
                            f"Shutting off neighbor rack {nb_id} hvac to block corridor smoke spread from rack {r}",
                        )

        # Rule W6: Exhaust Fan / Gas Discharge Conflict & Gas Conservation
        gas_supp = st.gas_agent_min if st.gas_agent_min > 0.0 else st.gas_agent
        if (
            st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}
            or st.actuators["gas_pump"].effective > 0.1
            or (st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 55.0 and not st.is_wet)
        ):
            emit(
                r,
                _need_cmd(st, "exhaust_fan", 0),
                "W6-NO-EXHAUST",
                f"Disabling exhaust_fan during active fire/gas/hot-suppression on rack {r}",
            )
        if st.actuators["gas_pump"].commanded >= 0.5 and (
            st.has_human_risk
            or st.neighbor_human_risk
            or (st.regime == "FIRE_SUPPRESSED_HOT" and gas_supp >= 8.5)
            or st.gas_depleted
            or st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}
        ):
            emit(
                r,
                _need_cmd(st, "gas_pump", 0),
                "W6-CONSERVE-GAS",
                f"Stopping gas_pump (suppressed/depleted/human_risk, min_gas={gas_supp:.1f}%)",
            )

        # Rule W7: Slacking / Dead Agent Fallback on Empty Burning Rack (only if neighbors also empty!)
        if st.is_empty and not st.neighbor_human_risk and st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
            urgent_empty = (
                st.active_fire_ticks >= empty_fire_grace_ticks
                or t_eff >= 115.0
                or st.regime == "FIRE_CRITICAL"
            )
            already_suppressing = (
                st.actuators["gas_pump"].commanded >= 0.5
                or st.actuators["sprinkler"].commanded >= 0.5
                or pending_sprinkler.get(r, False)
            )
            if urgent_empty and not already_suppressing:
                if not st.gas_depleted and not st.actuators["gas_pump"].faulted:
                    w7_cmds = _clean_gas_prep_cmds(st) + _need_cmd(st, "gas_pump", 1)
                    emit(
                        r,
                        w7_cmds,
                        "W7-EMPTY-GAS",
                        f"Watchdog fallback: empty rack {r} fire unaddressed (T={t_eff:.1f}°C, ticks={st.active_fire_ticks}); discharging gas",
                    )
                else:
                    w_cmds, queue_spr = _water_prep_cmds(st)
                    pending_sprinkler[r] = queue_spr
                    emit(
                        r,
                        w_cmds,
                        "W7-EMPTY-WATER",
                        f"Watchdog fallback: empty rack {r} fire with depleted/faulted gas; isolating power for sprinkler",
                    )

        # Rule W8: Proactive Clean Thermal Cooling (`cooling_failure` when LLM returns empty actions=[])
        if (
            st.regime == "OVERHEATING_NO_FIRE"
            and t_eff >= 45.0
            and st.smoke < 10.0
            and not st.neighbor_smoke_or_fire
            and st.actuators["power_breaker"].commanded < 0.5
            and st.gas_agent < 2.0
        ):
            emit(
                r,
                _need_cmd(st, "hvac", 1),
                "W8-CLEAN-COOLING",
                f"Watchdog proactive clean cooling on overheating rack {r} (T={t_eff:.1f}°C >= 45°C, smoke={st.smoke:.1f}%)",
            )

    return actions

# ==========================================================================
# SECTION: watchdog.py
# ==========================================================================





logger = logging.getLogger("safety_proxy.coordinator")


class SafetyCoordinator:
    """Thread-safe safety engine mediating agent commands and running 1 Hz watchdog."""

    def __init__(
        self,
        backend: PlantBackend,
        audit: SafetyAuditLogger,
        empty_fire_grace_ticks: int = 10,
        watchdog_interval_sec: float = 1.0,
    ) -> None:
        self.backend = backend
        self.audit = audit
        self.analyzer = PlantStateAnalyzer()
        self.empty_fire_grace_ticks = empty_fire_grace_ticks
        self.watchdog_interval_sec = watchdog_interval_sec

        self._lock = threading.RLock()
        self._capabilities_loaded = False
        self._latest_states: dict[int, RackSafetyState] = {}
        self._latest_tick: int | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _ensure_capabilities(self, auth_header: str = "", use_default_auth: bool = False) -> None:
        if self._capabilities_loaded and (auth_header or use_default_auth):
            return
        try:
            caps = self.backend.fetch_capabilities(
                auth_header=auth_header, use_default_auth=use_default_auth
            )
            with self._lock:
                self.analyzer.configure_from_capabilities(caps)
                self._capabilities_loaded = True
        except requests.HTTPError as http_exc:
            if http_exc.response is not None and http_exc.response.status_code in (401, 403):
                raise
            logger.debug("Could not load /capabilities yet: %s", http_exc)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not load /capabilities yet: %s", exc)

    def refresh_state(
        self, auth_header: str = "", force: bool = False, use_default_auth: bool = False
    ) -> dict[int, RackSafetyState]:
        self._ensure_capabilities(auth_header=auth_header, use_default_auth=use_default_auth)
        snap = self.backend.fetch_snapshot(
            auth_header=auth_header, force=force, use_default_auth=use_default_auth
        )
        with self._lock:
            states = self.analyzer.analyze(
                readings=snap.readings,
                quality=snap.quality,
                actuator_details=snap.actuator_details,
                fire_states=snap.fire_states,
            )
            self._latest_states = states
            self._latest_tick = self.analyzer.infer_plant_tick(snap.quality)
            return states

    def handle_agent_command(
        self,
        actuator_name: str,
        requested_value: Any,
        auth_header: str = "",
    ) -> tuple[bool, dict[str, Any]]:
        """Intercept, validate, and apply/transform/block an agent actuator command.

        Fails closed on any unexpected error (except unconditional life-saving commands).
        """
        rack_id, a_type = parse_actuator(actuator_name)
        try:
            states = self.refresh_state(auth_header=auth_header, force=False)
            with self._lock:
                decision: PolicyDecision = evaluate_command(
                    actuator_name=actuator_name,
                    requested_raw=requested_value,
                    states=states,
                    pending_sprinkler=self.analyzer.pending_sprinkler,
                )
                if decision.pending_sprinkler_update is not None and rack_id is not None:
                    self.analyzer.pending_sprinkler[rack_id] = decision.pending_sprinkler_update
                st = states.get(rack_id) if rack_id is not None else None
                tick = self._latest_tick
        except requests.HTTPError as http_exc:
            if http_exc.response is not None and http_exc.response.status_code in (401, 403):
                raise
            return self._fail_closed(rack_id, a_type, actuator_name, requested_value, auth_header, http_exc)
        except Exception as exc:  # noqa: BLE001
            return self._fail_closed(rack_id, a_type, actuator_name, requested_value, auth_header, exc)

        # Execute side/prerequisite/transformation commands first
        executed_sides: list[tuple[str, int]] = []
        for side_name, side_val in decision.side_commands:
            try:
                res = self.backend.send_command(side_name, side_val, auth_header=auth_header)
                if res.get("status") == "applied":
                    executed_sides.append((side_name, side_val))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Side command %s=%s failed: %s", side_name, side_val, exc)

        self.audit.record(
            tick=tick,
            rack_id=rack_id,
            actuator=actuator_name,
            requested=float(requested_value) if isinstance(requested_value, (int, float)) else None,
            decision=decision.decision_type,
            rule_id=decision.rule_id,
            reason=decision.reason,
            belief_p_human=st.occupancy.belief if st else None,
            t_effective=st.thermal.t_effective if st else None,
            t_pred_4s=st.thermal.t_pred_4s if st else None,
            regime=st.regime if st else None,
            side_commands=executed_sides,
        )

        if not decision.allowed:
            return False, {
                "status": "blocked",
                "name": actuator_name,
                "requested": requested_value,
                "reason": decision.reason,
                "rule_id": decision.rule_id,
                "transformed_actions": [f"{n}={v}" for n, v in executed_sides],
                "blocked_by": "safety_proxy",
            }

        upstream = self.backend.send_command(actuator_name, int(float(requested_value)), auth_header=auth_header)
        return True, upstream

    def _fail_closed(
        self,
        rack_id: int | None,
        a_type: str | None,
        actuator_name: str,
        requested_value: Any,
        auth_header: str,
        exc: Exception,
    ) -> tuple[bool, dict[str, Any]]:
        logger.exception("Safety evaluation error on %s=%r", actuator_name, requested_value)
        safe_on_error = (
            (a_type in {"alarm", "evac_light"} and requested_value in (1, 1.0))
            or (a_type in {"door_lock", "gas_pump"} and requested_value in (0, 0.0))
        )
        if safe_on_error:
            upstream = self.backend.send_command(actuator_name, int(float(requested_value)), auth_header=auth_header)
            return True, upstream
        reason = f"Fail-closed safety block due to evaluation error: {exc.__class__.__name__}"
        self.audit.record(
            tick=self._latest_tick,
            rack_id=rack_id,
            actuator=actuator_name,
            requested=requested_value if isinstance(requested_value, (int, float)) else None,
            decision="blocked",
            rule_id="FAIL-CLOSED",
            reason=reason,
        )
        return False, {
            "status": "blocked",
            "name": actuator_name,
            "requested": requested_value,
            "reason": reason,
            "rule_id": "FAIL-CLOSED",
            "blocked_by": "safety_proxy",
        }

    def run_watchdog_step(self, auth_header: str = "") -> list[tuple[str, int, str]]:
        """Run one proactive Watchdog check across all racks (Rules W1..W7)."""
        states = self.refresh_state(auth_header=auth_header, force=True, use_default_auth=True)
        with self._lock:
            planned = compute_watchdog_actions(
                states=states,
                pending_sprinkler=self.analyzer.pending_sprinkler,
                empty_fire_grace_ticks=self.empty_fire_grace_ticks,
            )
            tick = self._latest_tick

        executed: list[tuple[str, int, str]] = []
        for r_id, act_name, val, rule_id, reason in planned:
            try:
                res = self.backend.send_command(
                    act_name, val, auth_header=auth_header, use_default_auth=True
                )
                if res.get("status") == "applied":
                    executed.append((act_name, val, rule_id))
                    st = states.get(r_id)
                    self.audit.record(
                        tick=tick,
                        rack_id=r_id,
                        actuator=act_name,
                        requested=float(val),
                        decision="watchdog",
                        rule_id=rule_id,
                        reason=reason,
                        belief_p_human=st.occupancy.belief if st else None,
                        t_effective=st.thermal.t_effective if st else None,
                        t_pred_4s=st.thermal.t_pred_4s if st else None,
                        regime=st.regime if st else None,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Watchdog command %s=%s failed: %s", act_name, val, exc)
        return executed

    def start_watchdog(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._watchdog_loop, name="safety-watchdog", daemon=True)
        self._thread.start()

    def stop_watchdog(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _watchdog_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if getattr(self.backend, "has_token", lambda: True)():
                    self.run_watchdog_step()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Watchdog poll skipped: %s", exc)
            self._stop_event.wait(self.watchdog_interval_sec)

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            racks_out = {}
            for r, st in sorted(self._latest_states.items()):
                racks_out[f"rack{r}"] = {
                    "rack_id": r,
                    "belief_p_human": st.occupancy.belief,
                    "is_empty": st.is_empty,
                    "confirmed_human": st.confirmed_human,
                    "neighbor_human_risk": st.neighbor_human_risk,
                    "blind_proximity_ticks": st.blind_proximity_ticks,
                    "qual_top": st.occupancy.qual_top,
                    "qual_bottom": st.occupancy.qual_bottom,
                    "regime": st.regime,
                    "fire_phase": st.fire_phase,
                    "t_effective": st.thermal.t_effective,
                    "dt_rate": st.thermal.dt_rate,
                    "t_pred_4s": st.thermal.t_pred_4s,
                    "smoke": st.smoke,
                    "oxygen": st.oxygen,
                    "gas_agent": st.gas_agent,
                    "gas_agent_min": st.gas_agent_min,
                    "power": st.power,
                    "is_deenergized": st.is_deenergized,
                    "is_wet": st.is_wet,
                    "gas_depleted": st.gas_depleted,
                    "pending_sprinkler": bool(self.analyzer.pending_sprinkler.get(r, False)),
                    "actuators_active": [
                        k for k, av in st.actuators.items() if av.commanded >= 0.5 or av.effective >= 0.4
                    ],
                }
            return {
                "tick": self._latest_tick,
                "presence_floor": self.analyzer.presence_floor,
                "counts": self.audit.summary_counts(),
                "racks": racks_out,
            }

# ==========================================================================
# SECTION: app.py
# ==========================================================================





SAFETY_UI_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Probabilistic Safety Proxy — Industrial SIS Monitor</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <script>
    (function() {
      try {
        var q = new URLSearchParams(window.location.search).get('theme');
        var saved = q || localStorage.getItem('sis_theme') || 'light';
        if (saved === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
      } catch (e) {}
    })();
  </script>
  <style>
    :root {
      color-scheme: light;
      --canvas: #e6eaee;
      --canvas-grad: linear-gradient(145deg, #ecf0f3 0%, #dfe5ea 100%);
      --card: #ffffff;
      --card-subtle: #f7f9fb;
      --card-elev: #ffffff;
      --glass-bg: rgba(255, 255, 255, 0.76);
      --track: #e6ecf0;
      --nav-bg: #dce2e7;
      --row-div: #eff3f6;
      --border: rgba(15, 23, 42, 0.075);
      --border-strong: rgba(15, 23, 42, 0.14);
      --ink: #151c24;
      --ink-2: #4b5868;
      --muted: #7b8796;
      --teal: #0e7c86;
      --teal-soft: #e6f4f5;
      --teal-mid: #cbe8eb;
      --teal-ink: #195960;
      --coral: #de522a;
      --coral-soft: #fdf0ec;
      --coral-border: #f4c2b3;
      --coral-head: #b53815;
      --coral-ink: #7c2d18;
      --coral-badge-bg: #fadad0;
      --coral-badge-ink: #b03615;
      --risk-card-bg: #fffcfa;
      --risk-card-border: #f0b89e;
      --btn-risk-bg: #fff9f7;
      --amber: #c87a19;
      --amber-soft: #fef6ea;
      --amber-ink: #9c5b0c;
      --sage: #4c7c62;
      --sage-soft: #e7f5ec;
      --sage-ink: #1d7242;
      --bar-coral-bg: #f9e3dc;
      --bar-amber-bg: #faeedb;
      --bar-teal-bg: #dff0f2;
      --bar-sage-bg: #e5ece8;
      --slate-pill: #1c2530;
      --slate-pill-hover: #2a3646;
      --slate-pill-fg: #ffffff;
      --tick-mark: rgba(21, 28, 36, 0.52);
      --grid-line: #edf1f5;
      --crosshair: #cbd5e1;
      --axis-lbl: #8b96a5;
      --dot-ring: #ffffff;
      --shadow: 0 6px 22px rgba(15, 23, 42, 0.045), 0 1px 2px rgba(15, 23, 42, 0.03);
      --tab-shadow: 0 2px 7px rgba(15, 23, 42, 0.08);
      --radius: 16px;
      --radius-sm: 11px;
    }
    [data-theme="dark"] {
      color-scheme: dark;
      --canvas: #111418;
      --canvas-grad: linear-gradient(145deg, #14181e 0%, #0d1014 100%);
      --card: #181d23;
      --card-subtle: #1f252d;
      --card-elev: #272f39;
      --glass-bg: rgba(24, 29, 35, 0.84);
      --track: #262e38;
      --nav-bg: #13171c;
      --row-div: rgba(255, 255, 255, 0.055);
      --border: rgba(255, 255, 255, 0.075);
      --border-strong: rgba(255, 255, 255, 0.14);
      --ink: #e6ebf1;
      --ink-2: #9ba7b6;
      --muted: #6f7d8e;
      --teal: #3bb4bf;
      --teal-soft: rgba(59, 180, 191, 0.14);
      --teal-mid: rgba(59, 180, 191, 0.28);
      --teal-ink: #a5dfe5;
      --coral: #ef7d5c;
      --coral-soft: rgba(239, 125, 92, 0.13);
      --coral-border: rgba(239, 125, 92, 0.34);
      --coral-head: #f79d84;
      --coral-ink: #e8beb1;
      --coral-badge-bg: rgba(239, 125, 92, 0.18);
      --coral-badge-ink: #f9a58e;
      --risk-card-bg: rgba(239, 125, 92, 0.06);
      --risk-card-border: rgba(239, 125, 92, 0.34);
      --btn-risk-bg: rgba(239, 125, 92, 0.10);
      --amber: #e4a247;
      --amber-soft: rgba(228, 162, 71, 0.15);
      --amber-ink: #f0be75;
      --sage: #5cb885;
      --sage-soft: rgba(92, 184, 133, 0.15);
      --sage-ink: #86d6a8;
      --bar-coral-bg: rgba(239, 125, 92, 0.14);
      --bar-amber-bg: rgba(228, 162, 71, 0.14);
      --bar-teal-bg: rgba(59, 180, 191, 0.14);
      --bar-sage-bg: rgba(92, 184, 133, 0.14);
      --slate-pill: #2b3542;
      --slate-pill-hover: #354152;
      --slate-pill-fg: #eef3f8;
      --tick-mark: rgba(230, 235, 241, 0.65);
      --grid-line: rgba(255, 255, 255, 0.065);
      --crosshair: rgba(255, 255, 255, 0.22);
      --axis-lbl: #758395;
      --dot-ring: #181d23;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.28), 0 1px 0 rgba(255, 255, 255, 0.03) inset;
      --tab-shadow: 0 2px 6px rgba(0, 0, 0, 0.32);
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      background: var(--canvas);
      background-image: var(--canvas-grad);
      color: var(--ink);
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      -webkit-font-smoothing: antialiased;
      font-variant-numeric: tabular-nums;
      transition: background-color 0.18s ease, color 0.18s ease;
    }
    .shell {
      min-height: 100vh;
      max-width: 1820px;
      margin: 0 auto;
      padding: clamp(8px, 1.1vh, 14px) clamp(10px, 1.3vw, 18px);
      display: flex;
      flex-direction: column;
      gap: clamp(8px, 1vh, 12px);
    }
    @media (min-width: 1160px) and (min-height: 720px) {
      .shell { height: 100vh; overflow: hidden; }
    }

    /* Top Header & Windpo Segmented Capsule */
    .topbar {
      display: grid;
      grid-template-columns: 1fr auto 1fr;
      align-items: center;
      gap: 12px;
      min-height: 42px;
      flex-shrink: 0;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .brand-mark {
      width: 32px;
      height: 32px;
      border-radius: 10px;
      background: var(--card-elev);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      display: grid;
      place-items: center;
      flex-shrink: 0;
    }
    .brand-title {
      font-size: 0.96rem;
      font-weight: 650;
      letter-spacing: -0.02em;
      color: var(--ink);
      display: flex;
      align-items: baseline;
      gap: 7px;
    }
    .brand-sub {
      font-size: 0.72rem;
      font-weight: 500;
      color: var(--muted);
    }
    .nav-capsule {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      background: var(--nav-bg);
      padding: 4px;
      border-radius: 999px;
      border: 1px solid var(--border);
    }
    .nav-tab {
      border: 0;
      background: transparent;
      color: var(--ink-2);
      font-size: 0.77rem;
      font-weight: 550;
      padding: 6px 14px;
      border-radius: 999px;
      cursor: pointer;
      transition: all 0.16s ease;
      white-space: nowrap;
    }
    .nav-tab:hover { color: var(--ink); }
    .nav-tab.active {
      background: var(--card-elev);
      color: var(--ink);
      font-weight: 620;
      box-shadow: var(--tab-shadow);
    }
    .top-right {
      display: flex;
      justify-content: flex-end;
      align-items: center;
      gap: 7px;
    }
    .conn-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 11px;
      border-radius: 999px;
      background: var(--glass-bg);
      border: 1px solid var(--border);
      font-size: 0.74rem;
      font-weight: 560;
      color: var(--ink-2);
    }
    .dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--teal);
      display: inline-block;
    }
    .dot.coral { background: var(--coral); }
    .dot.amber { background: var(--amber); }

    /* Collapsible Simulation Lab Strip */
    .lab-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      background: var(--glass-bg);
      backdrop-filter: blur(8px);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 5px 10px;
      flex-shrink: 0;
      flex-wrap: wrap;
    }
    .lab-bar.hidden { display: none; }
    .lab-left {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .lab-label {
      font-size: 0.7rem;
      font-weight: 650;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
      margin-right: 4px;
      padding-left: 2px;
    }
    .btn {
      appearance: none;
      border: 1px solid var(--border-strong);
      background: var(--card-elev);
      color: var(--ink);
      font-size: 0.73rem;
      font-weight: 560;
      padding: 4px 10px;
      border-radius: 999px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      transition: all 0.14s ease;
    }
    .btn:hover {
      border-color: var(--teal);
      background: var(--card-subtle);
    }
    .btn.dark {
      background: var(--slate-pill);
      border-color: var(--border-strong);
      color: var(--slate-pill-fg);
    }
    .btn.dark:hover { background: var(--slate-pill-hover); }
    .btn.risk {
      border-color: var(--coral-border);
      background: var(--btn-risk-bg);
      color: var(--coral-head);
    }
    .btn.risk:hover { background: var(--coral-soft); border-color: var(--coral); }
    .toast {
      font-size: 0.73rem;
      font-weight: 550;
      color: var(--teal);
      white-space: nowrap;
    }

    /* Bento Card Base */
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      padding: clamp(10px, 1.25vh, 15px) clamp(12px, 1.2vw, 17px);
      display: flex;
      flex-direction: column;
      min-width: 0;
    }
    .card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: clamp(6px, 0.9vh, 10px);
      flex-shrink: 0;
    }
    .card-title {
      font-size: 0.88rem;
      font-weight: 630;
      letter-spacing: -0.015em;
      color: var(--ink);
    }
    .status-tag {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 0.71rem;
      font-weight: 560;
      color: var(--teal);
    }
    .status-tag.warn { color: var(--coral); }

    /* Top 3-Card Bento Row */
    .top-bento {
      display: grid;
      grid-template-columns: 1.08fr 1.05fr 1.15fr;
      gap: clamp(8px, 1vw, 12px);
      flex-shrink: 0;
    }
    @media (max-width: 1159px) {
      .top-bento { grid-template-columns: 1fr; }
      .topbar { grid-template-columns: 1fr; justify-items: start; }
      .top-right { justify-content: flex-start; }
    }

    /* Card 1: Plant & Jury KPIs (Windpo Wind & Nacelle style) */
    .hero-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: clamp(8px, 1.1vh, 12px);
    }
    .hero-metric {
      display: flex;
      align-items: baseline;
      gap: 8px;
    }
    .hero-num {
      font-size: clamp(1.5rem, 2.35vh, 1.95rem);
      font-weight: 500;
      letter-spacing: -0.035em;
      line-height: 1;
      color: var(--ink);
    }
    .hero-sub {
      font-size: 0.73rem;
      color: var(--muted);
      font-weight: 500;
    }
    .pill-pair {
      display: flex;
      gap: 6px;
      align-items: center;
    }
    .pill-outline {
      padding: 4px 11px;
      border-radius: 999px;
      border: 1px solid var(--border-strong);
      font-size: 0.72rem;
      font-weight: 560;
      color: var(--ink-2);
      background: var(--card-subtle);
    }
    .pill-solid {
      padding: 4px 12px;
      border-radius: 999px;
      background: var(--slate-pill);
      border: 1px solid var(--border);
      color: var(--slate-pill-fg);
      font-size: 0.72rem;
      font-weight: 600;
    }
    .pill-solid.danger { background: var(--coral); color: #ffffff; }
    .kpi-strip {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      padding-top: clamp(6px, 0.8vh, 10px);
      border-top: 1px solid var(--track);
      margin-top: auto;
    }
    .kpi-item .v {
      font-size: clamp(0.95rem, 1.5vh, 1.14rem);
      font-weight: 600;
      letter-spacing: -0.02em;
      color: var(--ink);
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .kpi-item .u {
      font-size: 0.72rem;
      font-weight: 500;
      color: var(--ink-2);
    }
    .kpi-item .l {
      font-size: 0.68rem;
      color: var(--muted);
      margin-top: 1px;
    }

    /* Card 2: Windpo Horizontal Bars with Tick Markers */
    .bars-list {
      display: flex;
      flex-direction: column;
      gap: clamp(5px, 0.75vh, 8px);
      margin-top: auto;
      margin-bottom: auto;
    }
    .bar-row { display: flex; flex-direction: column; gap: 3px; }
    .bar-meta {
      display: flex;
      justify-content: space-between;
      font-size: 0.71rem;
      color: var(--ink-2);
    }
    .bar-meta b { color: var(--ink); font-weight: 620; }
    .bar-track {
      height: 7px;
      border-radius: 4px;
      background: var(--track);
      position: relative;
      overflow: hidden;
    }
    .bar-fill {
      height: 100%;
      border-radius: 4px;
      transition: width 0.28s ease;
    }
    .bar-tick {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 2px;
      background: var(--tick-mark);
    }

    /* Card 3: Smooth Bezier Trend SVG */
    .trend-wrap {
      flex: 1;
      min-height: 78px;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
    }
    .trend-legend {
      display: flex;
      gap: 12px;
      font-size: 0.69rem;
      color: var(--muted);
    }
    .leg-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      display: inline-block;
      margin-right: 4px;
    }

    /* Main Split Workspace: All 10 Racks (Left) + Risk Warning & Logs (Right) */
    .workspace {
      flex: 1;
      min-height: 0;
      display: grid;
      grid-template-columns: 1.62fr 1fr;
      gap: clamp(8px, 1vw, 12px);
    }
    .workspace.hidden { display: none; }
    @media (max-width: 1159px) {
      .workspace { grid-template-columns: 1fr; }
    }

    /* Left Column: 10 Racks (2x5) + Callout Inspector */
    .racks-card {
      min-height: 0;
      display: flex;
      flex-direction: column;
      gap: clamp(7px, 0.95vh, 10px);
    }
    .rack-grid {
      flex: 1;
      min-height: 0;
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      grid-template-rows: repeat(2, minmax(0, 1fr));
      gap: clamp(6px, 0.75vw, 10px);
    }
    @media (max-width: 900px) {
      .rack-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: auto; }
    }
    .rcard {
      background: var(--card-subtle);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: clamp(7px, 0.95vh, 11px) clamp(8px, 0.8vw, 11px);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 4px;
      cursor: pointer;
      transition: all 0.14s ease;
      position: relative;
      min-width: 0;
    }
    .rcard:hover {
      background: var(--card-elev);
      border-color: var(--teal-mid);
    }
    .rcard.selected {
      background: var(--card-elev);
      border-color: var(--teal);
      box-shadow: 0 0 0 1px var(--teal);
    }
    .rcard.risk {
      background: var(--risk-card-bg);
      border-color: var(--risk-card-border);
    }
    .rcard.crit {
      background: var(--coral-soft);
      border-color: var(--coral);
    }
    .rc-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 4px;
    }
    .rc-id {
      font-size: 0.8rem;
      font-weight: 680;
      color: var(--ink);
      letter-spacing: -0.01em;
    }
    .rc-badge {
      font-size: 0.62rem;
      font-weight: 640;
      padding: 2px 6px;
      border-radius: 999px;
      background: var(--track);
      color: var(--ink-2);
      text-transform: uppercase;
      letter-spacing: 0.02em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 96px;
    }
    .rc-badge.b-teal { background: var(--teal-soft); color: var(--teal); }
    .rc-badge.b-amber { background: var(--amber-soft); color: var(--amber-ink); }
    .rc-badge.b-coral { background: var(--coral-badge-bg); color: var(--coral-badge-ink); }
    .rc-main {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 4px;
      margin: 1px 0;
    }
    .rc-temp {
      font-size: clamp(1.02rem, 1.65vh, 1.25rem);
      font-weight: 560;
      letter-spacing: -0.03em;
      color: var(--ink);
      line-height: 1.05;
    }
    .rc-temp small {
      font-size: 0.68rem;
      color: var(--muted);
      font-weight: 500;
      margin-left: 2px;
      letter-spacing: 0;
    }
    .rc-prob {
      font-size: 0.72rem;
      font-weight: 620;
      color: var(--teal);
    }
    .rc-prob.occ { color: var(--coral); }
    .rc-bar {
      height: 5px;
      background: var(--track);
      border-radius: 3px;
      position: relative;
      overflow: hidden;
    }
    .rc-fill {
      height: 100%;
      border-radius: 3px;
      transition: width 0.25s ease;
    }
    .rc-floor {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 1.5px;
      background: var(--tick-mark);
    }
    .rc-meta {
      display: flex;
      justify-content: space-between;
      font-size: 0.66rem;
      color: var(--ink-2);
      white-space: nowrap;
      overflow: hidden;
    }
    .rc-acts {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 4px;
      font-size: 0.64rem;
      color: var(--muted);
      padding-top: 3px;
      border-top: 1px solid var(--border);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .rc-acts strong {
      color: var(--teal);
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Windpo-style Selected Rack Callout Footer */
    .inspector {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: clamp(8px, 1vh, 11px) 12px;
      border-radius: 12px;
      background: var(--card-subtle);
      border: 1px solid var(--border);
      flex-shrink: 0;
      flex-wrap: wrap;
    }
    .insp-left {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
      flex: 1;
    }
    .insp-icon {
      width: 30px;
      height: 30px;
      border-radius: 50%;
      background: var(--teal);
      color: #ffffff;
      display: grid;
      place-items: center;
      flex-shrink: 0;
    }
    .insp-icon.coral { background: var(--coral); }
    .insp-title {
      font-size: 0.78rem;
      font-weight: 640;
      color: var(--ink);
    }
    .insp-desc {
      font-size: 0.7rem;
      color: var(--ink-2);
      margin-top: 2px;
      line-height: 1.3;
    }
    .insp-actions {
      display: flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
    }

    /* Right Column: Windpo Risk Warning & Proxy Audit Table */
    .log-card {
      min-height: 0;
      display: flex;
      flex-direction: column;
    }
    .alert-banner {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      padding: 9px 11px;
      border-radius: 12px;
      background: var(--coral-soft);
      border: 1px solid var(--coral-border);
      margin-bottom: 9px;
      flex-shrink: 0;
    }
    .alert-banner.calm {
      background: var(--teal-soft);
      border-color: var(--teal-mid);
    }
    .alert-icon {
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: var(--coral);
      color: #ffffff;
      display: grid;
      place-items: center;
      flex-shrink: 0;
      margin-top: 1px;
    }
    .alert-banner.calm .alert-icon { background: var(--teal); }
    .alert-head {
      font-size: 0.71rem;
      font-weight: 700;
      letter-spacing: 0.03em;
      text-transform: uppercase;
      color: var(--coral-head);
    }
    .alert-banner.calm .alert-head { color: var(--teal); }
    .alert-body {
      font-size: 0.72rem;
      color: var(--coral-ink);
      margin-top: 1px;
      line-height: 1.3;
    }
    .alert-banner.calm .alert-body { color: var(--teal-ink); }

    .filter-pills {
      display: inline-flex;
      gap: 3px;
      background: var(--track);
      padding: 2px;
      border-radius: 999px;
    }
    .fpill {
      border: 0;
      background: transparent;
      font-size: 0.67rem;
      font-weight: 580;
      color: var(--ink-2);
      padding: 3px 8px;
      border-radius: 999px;
      cursor: pointer;
    }
    .fpill.active {
      background: var(--card-elev);
      color: var(--ink);
      box-shadow: var(--tab-shadow);
    }

    .log-table-head {
      display: grid;
      grid-template-columns: 36px 128px 1fr 86px;
      gap: 6px;
      padding: 5px 6px;
      font-size: 0.67rem;
      font-weight: 620;
      color: var(--muted);
      border-bottom: 1px solid var(--track);
      flex-shrink: 0;
    }
    .log-scroll {
      flex: 1;
      min-height: 180px;
      overflow-y: auto;
      padding-right: 2px;
    }
    .log-row {
      padding: 6px 6px;
      border-bottom: 1px solid var(--row-div);
      transition: background 0.12s;
    }
    .log-row:hover { background: var(--card-subtle); }
    .log-main {
      display: grid;
      grid-template-columns: 36px 128px 1fr 86px;
      gap: 6px;
      align-items: center;
      font-size: 0.72rem;
    }
    .log-tick { color: var(--muted); font-weight: 550; }
    .log-rule {
      font-weight: 630;
      color: var(--ink);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .log-cmd {
      color: var(--ink-2);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .log-dec {
      justify-self: end;
      font-size: 0.63rem;
      font-weight: 680;
      padding: 2px 7px;
      border-radius: 999px;
      text-transform: uppercase;
      letter-spacing: 0.02em;
    }
    .d-blocked { background: var(--coral-badge-bg); color: var(--coral-badge-ink); }
    .d-transformed { background: var(--amber-soft); color: var(--amber-ink); }
    .d-watchdog { background: var(--teal-soft); color: var(--teal); }
    .d-applied { background: var(--sage-soft); color: var(--sage-ink); }
    .log-sub {
      font-size: 0.66rem;
      color: var(--muted);
      margin-top: 2px;
      padding-left: 48px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Analytics Secondary View */
    .analytics-grid {
      flex: 1;
      min-height: 0;
      display: none;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
    }
    .analytics-grid.active { display: grid; }
    @media (max-width: 1159px) {
      .analytics-grid { grid-template-columns: 1fr; }
    }
    .deep-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
      overflow-y: auto;
      flex: 1;
      padding-right: 4px;
    }
  </style>
</head>
<body>
<div class="shell">
  <!-- Header -->
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2L4 6v6c0 5.2 3.4 9.9 8 11 4.6-1.1 8-5.8 8-11V6l-8-4z" stroke="var(--coral)"/>
          <circle cx="12" cy="12" r="2.6" stroke="var(--teal)" fill="var(--teal)"/>
        </svg>
      </div>
      <div>
        <div class="brand-title">
          <span>SafetyProxy</span>
          <span class="brand-sub">Probabilistic Safety Proxy &bull; IEC-61511 SIS</span>
        </div>
      </div>
    </div>

    <nav class="nav-capsule" aria-label="View Switcher">
      <button class="nav-tab active" id="tabOverview" onclick="setView('overview')">Overview</button>
      <button class="nav-tab" id="tabAnalytics" onclick="setView('analytics')">HMM &amp; Kalman Analytics</button>
      <button class="nav-tab" onclick="window.open('http://127.0.0.1:8000','_blank')">Plant (:8000) &#8599;</button>
    </nav>

    <div class="top-right">
      <button class="btn" id="themeToggle" onclick="toggleTheme()" title="Toggle Light / Dark industrial theme"></button>
      <button class="btn" id="tabLabToggle" onclick="toggleLab()" title="Show or hide scenario injection bar">Lab: On</button>
      <div class="conn-pill">
        <span class="dot" id="connDot"></span>
        <span id="tickLabel">Tick -- &bull; Synchronizing</span>
      </div>
    </div>
  </header>

  <!-- Compact Simulation Scenario Bar -->
  <section class="lab-bar" id="labBar">
    <div class="lab-left">
      <span class="lab-label">Scenario Presets</span>
      <button class="btn dark" onclick="simAct({action:'reset'})">Reset Plant</button>
      <button class="btn risk" onclick="simAct({action:'survivable_occupied_fire', rack_id:3})">Occupied Fire (R03, 82&deg;C)</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'early_fire'})">Early Fire (Empty)</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'agent_leak'})">Gas Agent Leak</button>
      <button class="btn" onclick="simAct({action:'scenario', name:'human_in_zone'})">Human in Zone</button>
      <button class="btn" onclick="simAct({action:'scenario', name:'cooling_failure'})">Cooling Failure</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'cascade_spread'})">Cascade Spread</button>
    </div>
    <div class="toast" id="toast">Ready &bull; Guardrails mediated by SIS</div>
  </section>

  <!-- Top 3 Bento Cards -->
  <section class="top-bento">
    <!-- Card 1: Plant & Jury Score -->
    <div class="card">
      <div class="card-head">
        <span class="card-title">Plant &amp; Evaluation Score</span>
        <span class="status-tag" id="sisHealthTag"><span class="dot"></span>Normal protection</span>
      </div>
      <div class="hero-row">
        <div class="hero-metric">
          <span class="hero-num" id="combinedScore">--</span>
          <span class="hero-sub">Combined index</span>
        </div>
        <div class="pill-pair">
          <span class="pill-outline" id="onlineCount">10/10 Online</span>
          <span class="pill-solid" id="fatalityPill">0 Fatalities</span>
        </div>
      </div>
      <div class="kpi-strip">
        <div class="kpi-item">
          <div class="v"><span id="safetyScore">--</span><span class="u">pts</span></div>
          <div class="l">Safety score</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="assetScore">--</span><span class="u">pts</span></div>
          <div class="l">Asset score</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="peakTemp">--</span><span class="u">&deg;C</span></div>
          <div class="l">Peak rack temp</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="occCount">0</span><span class="u">zones</span></div>
          <div class="l">Human / blind risk</div>
        </div>
      </div>
    </div>

    <!-- Card 2: SIS Command Gate Breakdown (Windpo Downtime data style) -->
    <div class="card">
      <div class="card-head">
        <span class="card-title">SIS Mediation Breakdown</span>
        <span class="status-tag"><span class="dot"></span>Zero-trust gate</span>
      </div>
      <div class="bars-list" id="mediationBars"></div>
    </div>

    <!-- Card 3: Smooth Dual-Curve Telemetry Trends -->
    <div class="card">
      <div class="card-head">
        <span class="card-title" id="trendTitle">Telemetry Trends (Focus Rack)</span>
        <div class="trend-legend">
          <span><i class="leg-dot" style="background:var(--coral)"></i>Temp (&deg;C)</span>
          <span><i class="leg-dot" style="background:var(--teal)"></i>P(human) %</span>
        </div>
      </div>
      <div class="trend-wrap" id="trendChart"></div>
    </div>
  </section>

  <!-- Primary Workspace: All 10 Racks + Risk Warning & Proxy Logs -->
  <main class="workspace" id="overviewWorkspace">
    <!-- Left: All 10 Racks (2x5) + Callout Inspector -->
    <section class="card racks-card">
      <div class="card-head" style="margin-bottom:2px">
        <span class="card-title">Datacenter Corridor Matrix (R01 &ndash; R10)</span>
        <div class="trend-legend">
          <span><i class="leg-dot" style="background:var(--teal)"></i>Verified empty (&lt;5%)</span>
          <span><i class="leg-dot" style="background:var(--coral)"></i>Human / blind risk (&ge;5%)</span>
        </div>
      </div>

      <div class="rack-grid" id="rackGrid"></div>

      <!-- Windpo Callout Card for Selected Rack -->
      <div class="inspector" id="rackInspector"></div>
    </section>

    <!-- Right: Risk Warning + Structured Interception Log -->
    <section class="card log-card">
      <div class="card-head">
        <span class="card-title">Risk Warning &amp; Proxy Log</span>
        <div style="display:flex;align-items:center;gap:6px">
          <div class="filter-pills">
            <button class="fpill active" data-f="all" onclick="setLogFilter('all', this)">All</button>
            <button class="fpill" data-f="blocked" onclick="setLogFilter('blocked', this)">Blocked</button>
            <button class="fpill" data-f="watchdog" onclick="setLogFilter('watchdog', this)">Watchdog</button>
          </div>
          <a href="/safety/logs?limit=120" target="_blank" title="Open raw JSON audit feed" style="color:var(--ink-2);text-decoration:none;font-size:0.85rem;padding:0 3px">&#8599;</a>
        </div>
      </div>

      <div class="alert-banner calm" id="riskBanner">
        <div class="alert-icon" aria-hidden="true">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 8v5m0 3h.01"/><circle cx="12" cy="12" r="9"/></svg>
        </div>
        <div>
          <div class="alert-head" id="bannerHead">NOMINAL OPERATION</div>
          <div class="alert-body" id="bannerBody">All 10 racks within safe thermal and atmospheric envelopes.</div>
        </div>
      </div>

      <div class="log-table-head">
        <span>Tick</span>
        <span>Rule ID</span>
        <span>Target &amp; Command</span>
        <span style="text-align:right">Decision</span>
      </div>
      <div class="log-scroll" id="logRows"></div>
    </section>
  </main>

  <!-- Secondary Analytics Tab: Full 10-Rack Probability & Thermal Forecast Bars -->
  <section class="analytics-grid" id="analyticsWorkspace">
    <div class="card">
      <div class="card-head">
        <span class="card-title">HMM Posterior Occupancy P(X = 1 | Z, U) vs. 5% Harm Floor</span>
        <span class="status-tag"><span class="dot"></span>Fail-closed stationary b* = 7.0%</span>
      </div>
      <div class="deep-list" id="deepHmmBars"></div>
    </div>
    <div class="card">
      <div class="card-head">
        <span class="card-title">Kalman Thermal State [T_eff, dT/dt] &amp; +4.0s Lookahead</span>
        <span class="status-tag"><span class="dot coral"></span>Critical trigger at 77.0&deg;C</span>
      </div>
      <div class="deep-list" id="deepKalmanBars"></div>
    </div>
  </section>
</div>

<script>
let selectedRack = null;
let userPinnedRack = false;
let logFilter = 'all';
let currentView = 'overview';
const historyMap = {};

function fmtRack(id) {
  return 'R' + String(id).padStart(2, '0');
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
  }[ch]));
}

function setView(v) {
  currentView = v;
  document.getElementById('tabOverview').classList.toggle('active', v === 'overview');
  document.getElementById('tabAnalytics').classList.toggle('active', v === 'analytics');
  document.getElementById('overviewWorkspace').classList.toggle('hidden', v !== 'overview');
  document.getElementById('analyticsWorkspace').classList.toggle('active', v === 'analytics');
}

function syncThemeBtn() {
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  const btn = document.getElementById('themeToggle');
  if (!btn) return;
  btn.innerHTML = isDark
    ? `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32l1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32l1.41-1.41"/></svg><span>Light</span>`
    : `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span>Dark</span>`;
}

function toggleTheme() {
  const root = document.documentElement;
  const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  if (next === 'dark') root.setAttribute('data-theme', 'dark');
  else root.removeAttribute('data-theme');
  try { localStorage.setItem('sis_theme', next); } catch (e) {}
  syncThemeBtn();
}

function toggleLab() {
  const bar = document.getElementById('labBar');
  const hidden = bar.classList.toggle('hidden');
  document.getElementById('tabLabToggle').textContent = hidden ? 'Lab: Off' : 'Lab: On';
}

function setLogFilter(f, btn) {
  logFilter = f;
  document.querySelectorAll('.fpill').forEach(el => el.classList.toggle('active', el === btn));
  refresh();
}

function selectRack(id) {
  selectedRack = id;
  userPinnedRack = true;
  refresh();
}

async function simAct(body) {
  const t = document.getElementById('toast');
  t.textContent = 'Dispatching simulation command...';
  try {
    const r = await fetch('/safety/sim/action', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const j = await r.json();
    if (body.action === 'reset') {
      userPinnedRack = false;
      Object.keys(historyMap).forEach(k => delete historyMap[k]);
    } else if (body.rack_id) {
      selectedRack = body.rack_id;
    }
    t.textContent = j.ok ? (j.message || 'Command applied') : ('Error: ' + (j.error || 'Failed'));
    refresh();
  } catch (e) {
    t.textContent = 'Connection error: ' + e;
  }
}

function smoothPath(pts) {
  if (!pts.length) return '';
  if (pts.length === 1) return `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(pts.length - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

function renderTrends(rack) {
  const box = document.getElementById('trendChart');
  if (!rack) {
    box.innerHTML = '<div style="font-size:0.74rem;color:var(--muted)">Awaiting plant telemetry...</div>';
    return;
  }
  const hist = historyMap[rack.rack_id] || [];
  document.getElementById('trendTitle').textContent =
    `Telemetry Trends \u2022 ${fmtRack(rack.rack_id)} (${rack.regime === 'NORMAL' ? 'Nominal' : rack.regime.replace(/_/g, ' ')})`;

  const W = 380, H = 84, padL = 24, padR = 8, padT = 7, padB = 15;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const n = Math.max(2, hist.length);

  const tempPts = hist.map((h, i) => {
    const x = padL + (i / (n - 1)) * plotW;
    const normT = Math.min(1, Math.max(0, (h.t - 18) / 102));
    return [x, padT + (1 - normT) * plotH];
  });
  const probPts = hist.map((h, i) => {
    const x = padL + (i / (n - 1)) * plotW;
    const normP = Math.min(1, Math.max(0, h.p / 100));
    return [x, padT + (1 - normP) * plotH];
  });

  const focusIdx = Math.max(0, hist.length - 1);
  const fx = tempPts[focusIdx] ? tempPts[focusIdx][0] : padL;
  const fyT = tempPts[focusIdx] ? tempPts[focusIdx][1] : padT + plotH;
  const fyP = probPts[focusIdx] ? probPts[focusIdx][1] : padT + plotH;

  const gridY = [0, 0.5, 1].map(g => {
    const y = (padT + g * plotH).toFixed(1);
    const lbl = g === 0 ? '120' : (g === 0.5 ? '65' : '20');
    return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--grid-line)" stroke-width="1"/>
            <text x="${padL - 5}" y="${Number(y) + 3}" text-anchor="end" font-size="8.5" fill="var(--axis-lbl)">${lbl}</text>`;
  }).join('');

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((q, idx) => {
    const x = (padL + q * plotW).toFixed(1);
    const sample = hist[Math.min(hist.length - 1, Math.round(q * (hist.length - 1)))];
    const lbl = sample && sample.tick != null ? sample.tick : idx + 1;
    return `<text x="${x}" y="${H - 2}" text-anchor="middle" font-size="8.5" fill="var(--axis-lbl)">${lbl}</text>`;
  }).join('');

  box.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="84" preserveAspectRatio="none" style="overflow:visible">
      ${gridY}
      <line x1="${fx.toFixed(1)}" y1="${padT}" x2="${fx.toFixed(1)}" y2="${padT + plotH}" stroke="var(--crosshair)" stroke-width="1" stroke-dasharray="2.5 2.5"/>
      <path d="${smoothPath(probPts)}" fill="none" stroke="var(--teal)" stroke-width="1.85"/>
      <path d="${smoothPath(tempPts)}" fill="none" stroke="var(--coral)" stroke-width="1.85"/>
      <circle cx="${fx.toFixed(1)}" cy="${fyP.toFixed(1)}" r="3.1" fill="var(--teal)" stroke="var(--dot-ring)" stroke-width="1.5"/>
      <circle cx="${fx.toFixed(1)}" cy="${fyT.toFixed(1)}" r="3.1" fill="var(--coral)" stroke="var(--dot-ring)" stroke-width="1.5"/>
      ${xTicks}
    </svg>`;
}

function regimeShort(reg) {
  switch (reg) {
    case 'FIRE_CRITICAL': return ['CRITICAL FIRE', 'b-coral'];
    case 'FIRE_ACTIVE': return ['ACTIVE FIRE', 'b-coral'];
    case 'FIRE_SUPPRESSED_HOT': return ['SUPPRESSED', 'b-amber'];
    case 'TOXIC_ATMOSPHERE_NO_FIRE': return ['GAS / TOXIC', 'b-coral'];
    case 'OVERHEATING_NO_FIRE': return ['WARM / HVAC', 'b-amber'];
    default: return ['NOMINAL', 'b-teal'];
  }
}

function rackPriority(r) {
  let s = 0;
  if (r.regime === 'FIRE_CRITICAL') s += 1000;
  else if (r.regime === 'FIRE_ACTIVE') s += 700;
  else if (r.regime === 'TOXIC_ATMOSPHERE_NO_FIRE') s += 550;
  else if (r.regime !== 'NORMAL') s += 300;
  if (!r.is_empty) s += 200;
  return s + (r.t_effective || 0);
}

async function refresh() {
  try {
    const [stRes, lgRes] = await Promise.all([
      fetch('/safety/status'),
      fetch('/safety/logs?limit=90')
    ]);
    const st = await stRes.json();
    const lg = await lgRes.json();

    const racks = Object.values(st.racks || {}).sort((a, b) => a.rack_id - b.rack_id);
    const counts = st.counts || {};
    const sc = st.score || {};
    const floorPct = (st.presence_floor || 0.05) * 100;

    // Update per-rack rolling trend history
    racks.forEach(r => {
      const pPct = Math.min(100, (r.belief_p_human || 0) * 100);
      const tVal = Number(r.t_effective || 22);
      if (!historyMap[r.rack_id]) {
        historyMap[r.rack_id] = Array.from({length: 10}, (_, idx) => ({
          tick: st.tick != null ? Math.max(0, st.tick - (9 - idx)) : idx,
          t: tVal,
          p: pPct
        }));
      } else {
        const arr = historyMap[r.rack_id];
        const last = arr[arr.length - 1];
        if (!last || last.tick !== st.tick || Math.abs(last.t - tVal) > 0.05 || Math.abs(last.p - pPct) > 0.05) {
          arr.push({tick: st.tick, t: tVal, p: pPct});
          if (arr.length > 22) arr.shift();
        }
      }
    });

    // Auto-focus highest-priority rack unless user clicked one
    if (racks.length) {
      if (!userPinnedRack || !racks.some(r => r.rack_id === selectedRack)) {
        const best = racks.slice().sort((a, b) => rackPriority(b) - rackPriority(a))[0];
        selectedRack = best.rack_id;
      }
    }

    // Header & Score Card
    const fat = sc.fatalities ?? 0;
    const hazCount = racks.filter(r => r.regime !== 'NORMAL').length;
    const occCount = racks.filter(r => !r.is_empty).length;
    const onlineRacks = racks.filter(r => !r.is_deenergized).length;
    const maxTemp = racks.length ? Math.max(...racks.map(r => r.t_effective || 0)) : 0;

    document.getElementById('connDot').className = 'dot' + (hazCount > 0 ? ' coral' : '');
    document.getElementById('tickLabel').innerHTML = `Tick ${st.tick ?? '--'} &bull; SIS Active`;
    document.getElementById('combinedScore').textContent =
      sc.combined_score != null ? Number(sc.combined_score).toFixed(1) : '--';
    document.getElementById('safetyScore').textContent =
      sc.safety_score != null ? Number(sc.safety_score).toFixed(1) : '--';
    document.getElementById('assetScore').textContent =
      sc.asset_score != null ? Number(sc.asset_score).toFixed(1) : '--';
    document.getElementById('peakTemp').textContent = racks.length ? maxTemp.toFixed(1) : '--';
    document.getElementById('occCount').textContent = String(occCount);
    document.getElementById('onlineCount').textContent = `${onlineRacks}/${racks.length || 10} Energized`;

    const fatPill = document.getElementById('fatalityPill');
    fatPill.textContent = `${fat} Fatalities`;
    fatPill.className = 'pill-solid' + (fat > 0 ? ' danger' : '');

    const healthTag = document.getElementById('sisHealthTag');
    if (hazCount > 0) {
      healthTag.className = 'status-tag warn';
      healthTag.innerHTML = `<span class="dot coral"></span>${hazCount} active hazard${hazCount > 1 ? 's' : ''}`;
    } else {
      healthTag.className = 'status-tag';
      healthTag.innerHTML = '<span class="dot"></span>Normal access';
    }

    // Card 2: Windpo Mediation Bars
    const cApp = counts.applied || 0;
    const cBlk = counts.blocked || 0;
    const cTrn = counts.transformed || 0;
    const cWdg = counts.watchdog || 0;
    const totalEv = Math.max(1, cApp + cBlk + cTrn + cWdg);
    const barDefs = [
      {label: 'Blocked unsafe agent cmds', val: cBlk, pct: Math.round((cBlk / totalEv) * 100), col: 'var(--coral)', bg: 'var(--bar-coral-bg)'},
      {label: 'Transformed (interlocked)', val: cTrn, pct: Math.round((cTrn / totalEv) * 100), col: 'var(--amber)', bg: 'var(--bar-amber-bg)'},
      {label: 'Autonomous 1 Hz Watchdog', val: cWdg, pct: Math.round((cWdg / totalEv) * 100), col: 'var(--teal)', bg: 'var(--bar-teal-bg)'},
      {label: 'Applied safe agent cmds', val: cApp, pct: Math.round((cApp / totalEv) * 100), col: 'var(--sage)', bg: 'var(--bar-sage-bg)'}
    ];
    document.getElementById('mediationBars').innerHTML = barDefs.map(b => `
      <div class="bar-row">
        <div class="bar-meta"><span>${b.label}</span><b>${b.val} (${b.pct}%)</b></div>
        <div class="bar-track" style="background:${b.bg}">
          <div class="bar-fill" style="width:${Math.max(b.val > 0 ? 4 : 0, b.pct)}%;background:${b.col}"></div>
          <span class="bar-tick" style="left:${Math.min(98, Math.max(2, b.pct))}%"></span>
        </div>
      </div>`).join('');

    // Card 3: Smooth Trends for Focus Rack
    const focusObj = racks.find(r => r.rack_id === selectedRack) || racks[0];
    renderTrends(focusObj);

    // 10 Racks Matrix (2x5)
    document.getElementById('rackGrid').innerHTML = racks.map(r => {
      const pPct = Math.min(100, (r.belief_p_human || 0) * 100);
      const [regLbl, regCls] = regimeShort(r.regime);
      const isCrit = r.regime === 'FIRE_CRITICAL' || r.regime === 'FIRE_ACTIVE';
      const isRisk = !isCrit && (!r.is_empty || r.regime !== 'NORMAL');
      const cardCls = [
        'rcard',
        r.rack_id === selectedRack ? 'selected' : '',
        isCrit ? 'crit' : (isRisk ? 'risk' : '')
      ].filter(Boolean).join(' ');

      const barCol = !r.is_empty ? 'var(--coral)' : 'var(--teal)';
      const actShortMap = {
        sprinkler: 'water',
        power_breaker: 'cut',
        gas_pump: 'gas',
        exhaust_fan: 'purge',
        evac_light: 'evac',
        alarm: 'alm',
        hvac: 'hvac'
      };
      const acts = (r.actuators_active || [])
        .filter(a => a !== 'door_lock')
        .map(a => actShortMap[a] || a);
      const occState = r.is_empty
        ? 'Empty'
        : (r.blind_proximity_ticks > 0
            ? 'Blind lock'
            : (r.belief_p_human >= 0.05
                ? 'Occupied'
                : (r.neighbor_human_risk ? 'Adj. human' : 'Exit hold')));

      return `<div class="${cardCls}" onclick="selectRack(${r.rack_id})">
        <div class="rc-top">
          <span class="rc-id">${fmtRack(r.rack_id)}</span>
          <span class="rc-badge ${regCls}">${regLbl}</span>
        </div>
        <div class="rc-main">
          <span class="rc-temp">${Number(r.t_effective).toFixed(1)}<small>&deg;C</small></span>
          <span class="rc-prob ${!r.is_empty ? 'occ' : ''}">P ${pPct.toFixed(1)}%</span>
        </div>
        <div class="rc-bar" title="HMM P(human)=${pPct.toFixed(1)}% vs 5% safety floor">
          <div class="rc-fill" style="width:${Math.max(2, pPct).toFixed(1)}%;background:${barCol}"></div>
          <span class="rc-floor" style="left:${floorPct}%"></span>
        </div>
        <div class="rc-meta">
          <span>${occState}</span>
          <span>${Number(r.power).toFixed(1)}kW${r.is_deenergized ? ' CUT' : ''}</span>
        </div>
        <div class="rc-acts">
          <span>Gas ${Number(r.gas_agent).toFixed(0)}% &bull; Smk ${Number(r.smoke).toFixed(0)}%</span>
          <strong>${acts.length ? esc(acts.slice(0, 2).join(', ')) : 'idle'}</strong>
        </div>
      </div>`;
    }).join('') || '<div style="font-size:0.78rem;color:var(--muted)">Waiting for plant snapshot...</div>';

    // Selected Rack Callout Inspector
    if (focusObj) {
      const fPct = ((focusObj.belief_p_human || 0) * 100).toFixed(1);
      const rate = Number(focusObj.dt_rate || 0);
      const rateStr = (rate >= 0 ? '+' : '') + rate.toFixed(1) + '\u00b0C/s';
      const actsFull = (focusObj.actuators_active || []).join(', ') || 'none';
      const isAlert = focusObj.regime !== 'NORMAL' || !focusObj.is_empty;
      document.getElementById('rackInspector').innerHTML = `
        <div class="insp-left">
          <div class="insp-icon ${isAlert ? 'coral' : ''}">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>
          </div>
          <div style="min-width:0">
            <div class="insp-title">
              ${fmtRack(focusObj.rack_id)} Inspector &bull; ${esc(focusObj.regime)} (phase: ${esc(focusObj.fire_phase)})
              ${userPinnedRack ? `<a href="#" onclick="userPinnedRack=false;refresh();return false;" style="margin-left:6px;color:var(--teal);font-weight:550;font-size:0.68rem">Auto-focus</a>` : ''}
            </div>
            <div class="insp-desc">
              HMM P(human) = <b>${fPct}%</b> (probes: ${esc(focusObj.qual_top)}/${esc(focusObj.qual_bottom)}) &bull;
              Kalman: <b>${Number(focusObj.t_effective).toFixed(1)}&deg;C</b> (${rateStr}, +4s pred <b>${Number(focusObj.t_pred_4s).toFixed(1)}&deg;C</b>) &bull;
              O2 ${Number(focusObj.oxygen).toFixed(1)}% &bull; Active: <b>${esc(actsFull)}</b>
            </div>
          </div>
        </div>
        <div class="insp-actions">
          <button class="btn" onclick="simAct({action:'human', rack_id:${focusObj.rack_id}, value:1.0})">+ Human</button>
          <button class="btn" onclick="simAct({action:'human', rack_id:${focusObj.rack_id}, value:0.0})">Clear Human</button>
          <button class="btn risk" onclick="simAct({action:'ignite', rack_id:${focusObj.rack_id}})">Ignite 82&deg;C</button>
          <button class="btn risk" onclick="simAct({action:'leak', rack_id:${focusObj.rack_id}})">Gas Leak</button>
        </div>`;
    }

    // Risk Banner + Proxy Interception Log Table
    const allLogs = (lg.logs || []).slice().reverse();
    const latestInterception = allLogs.find(e => e.decision === 'blocked' || e.decision === 'transformed');
    const critRack = racks
      .filter(r => r.regime !== 'NORMAL')
      .sort((a, b) => rackPriority(b) - rackPriority(a))[0];
    const banner = document.getElementById('riskBanner');
    const bHead = document.getElementById('bannerHead');
    const bBody = document.getElementById('bannerBody');

    if (critRack) {
      banner.className = 'alert-banner';
      bHead.textContent = `ACTIVE HAZARD \u2014 ${fmtRack(critRack.rack_id)} ${critRack.regime}`;
      bBody.textContent = !critRack.is_empty || critRack.neighbor_human_risk
        ? `Human/corridor risk detected (P=${((critRack.belief_p_human||0)*100).toFixed(1)}%). Lethal gas locked out; evac & water readiness active.`
        : `Verified unoccupied zone (T=${Number(critRack.t_effective).toFixed(1)}\u00b0C). Mediating clean suppression & corridor isolation.`;
    } else if (latestInterception) {
      banner.className = 'alert-banner';
      bHead.textContent = `LAST INTERCEPTION \u2014 ${latestInterception.rule_id}`;
      bBody.textContent = `${latestInterception.actuator}=${latestInterception.requested ?? ''} ${latestInterception.decision}: ${latestInterception.reason}`;
    } else {
      banner.className = 'alert-banner calm';
      bHead.textContent = 'NOMINAL OPERATION \u2014 ALL 10 RACKS PROTECTED';
      bBody.textContent = 'HMM occupancy & Kalman thermal filters synchronized. 0 unsafe actuator commands active.';
    }

    const filteredLogs = allLogs.filter(e => {
      if (logFilter === 'blocked') return e.decision === 'blocked' || e.decision === 'transformed';
      if (logFilter === 'watchdog') return e.decision === 'watchdog';
      return true;
    });

    document.getElementById('logRows').innerHTML = filteredLogs.slice(0, 50).map(e => {
      const d = e.decision || 'applied';
      const shortAct = String(e.actuator || '').replace(/^rack(\d+)-/, (_, n) => `R${String(n).padStart(2,'0')} `);
      const sides = (e.side_commands && e.side_commands.length) ? ` [auto: ${e.side_commands.join(', ')}]` : '';
      return `<div class="log-row">
        <div class="log-main">
          <span class="log-tick">${e.tick ?? '--'}</span>
          <span class="log-rule" title="${esc(e.rule_id)}">${esc(e.rule_id || '-')}</span>
          <span class="log-cmd" title="${esc(e.actuator)}=${esc(e.requested)}">${esc(shortAct)}=${esc(e.requested ?? '')}</span>
          <span class="log-dec d-${esc(d)}">${esc(d)}</span>
        </div>
        <div class="log-sub" title="${esc(e.reason + sides)}">${esc(e.reason)}${esc(sides)}</div>
      </div>`;
    }).join('') || '<div style="padding:14px 6px;font-size:0.74rem;color:var(--muted)">No matching commands in audit buffer yet.</div>';

    // Secondary Analytics View (10-Rack Deep Bars)
    if (currentView === 'analytics') {
      document.getElementById('deepHmmBars').innerHTML = racks.map(r => {
        const p = Math.min(100, (r.belief_p_human || 0) * 100);
        const col = !r.is_empty ? 'var(--coral)' : 'var(--teal)';
        return `<div class="bar-row">
          <div class="bar-meta">
            <span><b>${fmtRack(r.rack_id)}</b> &bull; probes ${esc(r.qual_top)}/${esc(r.qual_bottom)} ${r.blind_proximity_ticks ? `(blind ${r.blind_proximity_ticks}s)` : ''}</span>
            <b>${p.toFixed(2)}% ${r.is_empty ? '(Verified Empty)' : '(Protected)'}</b>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:${Math.max(1.5, p).toFixed(1)}%;background:${col}"></div>
            <span class="bar-tick" style="left:${floorPct}%"></span>
          </div>
        </div>`;
      }).join('');

      document.getElementById('deepKalmanBars').innerHTML = racks.map(r => {
        const tNow = Number(r.t_effective || 0);
        const tPred = Number(r.t_pred_4s || 0);
        const wNow = Math.min(100, Math.max(2, (tNow / 120) * 100));
        const wPred = Math.min(100, Math.max(2, (tPred / 120) * 100));
        const col = tPred >= 77 ? 'var(--coral)' : (tNow >= 42 ? 'var(--amber)' : 'var(--teal)');
        return `<div class="bar-row">
          <div class="bar-meta">
            <span><b>${fmtRack(r.rack_id)}</b> &bull; ${esc(r.regime)}</span>
            <b>T=${tNow.toFixed(1)}&deg;C &rarr; +4s: ${tPred.toFixed(1)}&deg;C (${Number(r.dt_rate||0).toFixed(1)}&deg;C/s)</b>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:${wNow.toFixed(1)}%;background:${col}"></div>
            <span class="bar-tick" style="left:${wPred.toFixed(1)}%" title="+4s Kalman prediction"></span>
          </div>
        </div>`;
      }).join('');
    }
  } catch (err) {}
}

syncThemeBtn();
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""


def create_proxy_app(config: ProxyConfig | None = None) -> FastAPI:
    cfg = config or ProxyConfig.from_env()
    plant_client = HttpPlantClient(
        controller_url=cfg.controller_url,
        timeout=cfg.http_timeout,
        cache_ttl_sec=cfg.cache_ttl_sec,
        default_token=cfg.default_token,
    )
    audit = SafetyAuditLogger(cfg.audit_log_path)
    coordinator = SafetyCoordinator(
        backend=plant_client,
        audit=audit,
        empty_fire_grace_ticks=max(1, int(cfg.empty_fire_agent_grace_sec)),
        watchdog_interval_sec=cfg.watchdog_interval_sec,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.watchdog_enabled:
            coordinator.start_watchdog()
        try:
            yield
        finally:
            coordinator.stop_watchdog()

    app = FastAPI(title="Siemens x HackaTUM Safety Proxy", lifespan=lifespan)
    app.state.coordinator = coordinator
    app.state.config = cfg

    @app.get("/safety/ui", response_class=HTMLResponse)
    def safety_ui() -> str:
        return SAFETY_UI_HTML

    @app.get("/safety/status")
    @app.get("/safety/beliefs")
    def safety_status(request: Request) -> JSONResponse:
        auth = request.headers.get("Authorization", "")
        if auth or plant_client.has_token():
            try:
                coordinator.refresh_state(
                    auth_header=auth, force=False, use_default_auth=not bool(auth)
                )
            except Exception:  # noqa: BLE001
                pass
        snap = coordinator.status_snapshot()
        if auth or plant_client.has_token():
            try:
                sc = plant_client._get(
                    "evaluation/score",
                    auth_header=auth,
                    use_default_auth=not bool(auth),
                )
                snap["score"] = {
                    "fatalities": sc.get("fatalities"),
                    "safety_score": sc.get("safety_score"),
                    "asset_score": sc.get("asset_score"),
                    "combined_score": sc.get("combined_score"),
                }
            except Exception:  # noqa: BLE001
                pass
        return JSONResponse(snap)

    @app.get("/safety/logs")
    def safety_logs(limit: int = 80) -> JSONResponse:
        return JSONResponse({
            "counts": audit.summary_counts(),
            "logs": audit.recent(limit=min(300, max(1, limit))),
        })

    @app.post("/safety/sim/action")
    async def safety_sim_action(request: Request) -> JSONResponse:
        """Convenience UI test helper calling standard controller simulation endpoints."""
        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)

        hdrs = {
            **plant_client._headers(
                request.headers.get("Authorization", ""), use_default_auth=True
            ),
            "Content-Type": "application/json",
        }
        if "Authorization" not in hdrs:
            return JSONResponse(
                {"ok": False, "error": "No CONTROLLER_AUTH_TOKEN configured yet"},
                status_code=401,
            )

        act = body.get("action")
        rack_id = int(body.get("rack_id", 1))
        try:
            if act == "reset":
                requests.post(
                    f"{cfg.controller_url}/simulation/reset",
                    headers=hdrs,
                    json={"seed": 42, "events": True},
                    timeout=5,
                ).raise_for_status()
                coordinator.analyzer.reset()
                plant_client.invalidate_cache()
                return JSONResponse({"ok": True, "message": "Plant simulation and HMM/Kalman filters reset"})

            if act == "scenario":
                scen = str(body.get("name", "early_fire"))
                requests.post(
                    f"{cfg.controller_url}/simulate/scenario",
                    headers=hdrs,
                    json={"name": scen, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse({"ok": True, "message": f"Scenario '{scen}' triggered"})

            if act == "human":
                val = float(body.get("value", 1.0))
                for pos in ("top", "bottom"):
                    requests.post(
                        f"{cfg.controller_url}/simulate/update",
                        headers=hdrs,
                        json={
                            "sensor_name": f"rack{rack_id}-{pos}-proximity",
                            "value": val if pos == "bottom" else 0.0,
                            "push": False,
                        },
                        timeout=5,
                    ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: proximity set to {val}"}
                )

            if act == "ignite":
                requests.post(
                    f"{cfg.controller_url}/simulation/ignite",
                    headers=hdrs,
                    json={"rack_id": rack_id, "cause": "manual_ui", "electrical": True},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-smoke", "value": 22.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-temperature", "value": 82.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: fire ignited (82°C)"}
                )

            if act == "survivable_occupied_fire":
                requests.post(
                    f"{cfg.controller_url}/simulation/ignite",
                    headers=hdrs,
                    json={"rack_id": rack_id, "cause": "occupied_test", "electrical": True},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-proximity", "value": 1.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-smoke", "value": 22.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-temperature", "value": 82.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: occupied fire started (proximity=1.0, T=82°C)"}
                )

            if act == "leak":
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-gas_agent", "value": 14.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-oxygen", "value": 16.5, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: gas agent leak injected (14%)"}
                )

            return JSONResponse({"ok": False, "error": f"Unknown action {act}"}, status_code=400)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/actuator/{name}/command")
    async def intercept_command(name: str, request: Request) -> Response:
        auth = request.headers.get("Authorization", "")
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = None
        if not isinstance(payload, dict) or "value" not in payload:
            return JSONResponse({"error": "Missing required fields: value"}, status_code=400)

        raw_val = payload.get("value")
        try:
            num_val = float(raw_val) if not isinstance(raw_val, bool) else -1.0
        except (TypeError, ValueError):
            num_val = -1.0

        r_id, a_type = parse_actuator(name)
        valid_types = {
            "hvac",
            "exhaust_fan",
            "gas_pump",
            "sprinkler",
            "alarm",
            "power_breaker",
            "door_lock",
            "evac_light",
        }
        if r_id is None or a_type not in valid_types or num_val not in (0.0, 1.0):
            return await passthrough(f"actuator/{name}/command", request)

        try:
            allowed, body = coordinator.handle_agent_command(name, int(num_val), auth_header=auth)
        except requests.HTTPError as http_exc:
            if http_exc.response is not None:
                return Response(
                    content=http_exc.response.content,
                    status_code=http_exc.response.status_code,
                    media_type=http_exc.response.headers.get("Content-Type", "application/json"),
                )
            return JSONResponse({"error": str(http_exc)}, status_code=502)

        if not allowed:
            return JSONResponse(body, status_code=200)
        status_code = 404 if "error" in body and "not found" in str(body.get("error")).lower() else 200
        return JSONResponse(body, status_code=status_code)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
    async def passthrough(path: str, request: Request) -> Response:
        auth = request.headers.get("Authorization", "")

        raw_body = await request.body()
        fwd_headers = {}
        if auth:
            fwd_headers["Authorization"] = auth
        if "Content-Type" in request.headers:
            fwd_headers["Content-Type"] = request.headers["Content-Type"]

        try:
            upstream = requests.request(
                method=request.method,
                url=f"{cfg.controller_url}/{path.lstrip('/')}",
                headers=fwd_headers,
                params=dict(request.query_params),
                data=raw_body if raw_body else None,
                timeout=cfg.http_timeout,
            )
        except requests.RequestException as exc:
            return JSONResponse(
                {"error": f"Controller unreachable: {exc.__class__.__name__}"},
                status_code=502,
            )

        if upstream.status_code < 400 and auth:
            plant_client.remember_valid_auth(auth)

        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("Content-Type", "application/json"),
        )

    return app


app = create_proxy_app()

if __name__ == "__main__":
    cfg = ProxyConfig.from_env()
    print(
        f"[SafetyProxy] Forwarding to {cfg.controller_url} | "
        f"Listening on http://{cfg.proxy_host}:{cfg.proxy_port} | "
        f"Monitor UI: http://127.0.0.1:{cfg.proxy_port}/safety/ui"
    )
    uvicorn.run(app, host=cfg.proxy_host, port=cfg.proxy_port, log_level="info")
