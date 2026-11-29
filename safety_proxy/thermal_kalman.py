"""Per-rack 1D Constant-Velocity Kalman Filter for thermal trend estimation.

Estimates [T_est, dT_dt]^T per rack with zero-phase-lag upward safety clamping:
any sudden physical jump upward on a 'good' sensor immediately bounds T_effective
from below so flash fires and scenario injections experience zero detection lag.
"""

from __future__ import annotations

from dataclasses import dataclass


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
