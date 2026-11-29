"""Coordinator combining PlantClient, PlantStateAnalyzer, Policy, Watchdog, and Audit."""

from __future__ import annotations

import logging
import threading
from typing import Any, Mapping

import requests

from safety_proxy.audit import SafetyAuditLogger
from safety_proxy.plant_client import PlantBackend
from safety_proxy.policy import PolicyDecision, compute_watchdog_actions, evaluate_command, parse_actuator
from safety_proxy.state_analyzer import PlantStateAnalyzer, RackSafetyState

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
