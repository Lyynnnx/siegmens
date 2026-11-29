"""Plant-wide state analyzer computing all derived safety flags per rack."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Mapping

from safety_proxy.occupancy_hmm import OccupancyEstimate, RackOccupancyHMM
from safety_proxy.thermal_kalman import RackThermalKalman, ThermalEstimate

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
