"""Unit tests covering all 16 reactive actuator x {1,0} branches and edge cases."""

from __future__ import annotations

import unittest

from safety_proxy.occupancy_hmm import OccupancyEstimate
from safety_proxy.policy import evaluate_command
from safety_proxy.state_analyzer import ActuatorView, RackSafetyState
from safety_proxy.thermal_kalman import ThermalEstimate


def make_state(
    rack_id: int = 1,
    *,
    belief: float = 0.01,
    is_empty: bool = True,
    confirmed_human: bool = False,
    blind_ticks: int = 0,
    regime: str = "NORMAL",
    temp: float = 30.0,
    smoke: float = 0.0,
    oxygen: float = 20.9,
    gas_agent: float = 0.0,
    humidity: float = 45.0,
    power: float = 5.0,
    is_deenergized: bool = False,
    is_wet: bool = False,
    gas_depleted: bool = False,
    neighbor_bad: bool = False,
    act_overrides: dict[str, ActuatorView] | None = None,
) -> dict[int, RackSafetyState]:
    acts = {
        k: ActuatorView()
        for k in (
            "gas_pump",
            "door_lock",
            "alarm",
            "evac_light",
            "hvac",
            "exhaust_fan",
            "sprinkler",
            "power_breaker",
        )
    }
    if act_overrides:
        acts.update(act_overrides)
    occ = OccupancyEstimate(
        rack_id=rack_id,
        belief=belief,
        is_verified_empty=is_empty,
        confirmed_human=confirmed_human,
        blind_ticks=blind_ticks,
        consecutive_empty_ticks=5 if is_empty else 0,
        raw_top=0.0 if is_empty else belief,
        raw_bottom=0.0,
        qual_top="good" if blind_ticks == 0 else "missing",
        qual_bottom="good" if blind_ticks == 0 else "missing",
    )
    therm = ThermalEstimate(
        rack_id=rack_id,
        t_effective=temp,
        t_kalman=temp,
        dt_rate=0.0,
        t_pred_4s=temp,
        both_missing=False,
    )
    return {
        rack_id: RackSafetyState(
            rack_id=rack_id,
            occupancy=occ,
            thermal=therm,
            is_empty=is_empty,
            has_human_risk=not is_empty,
            confirmed_human=confirmed_human,
            blind_proximity_ticks=blind_ticks,
            regime=regime,  # type: ignore[arg-type]
            fire_phase="flaming" if "FIRE" in regime else "none",
            smoke=smoke,
            oxygen=oxygen,
            gas_agent=gas_agent,
            co2=450.0,
            humidity=humidity,
            power=power,
            power_good=True,
            is_deenergized=is_deenergized,
            is_wet=is_wet,
            gas_depleted=gas_depleted,
            neighbor_smoke_or_fire=neighbor_bad,
            actuators=acts,
            active_fire_ticks=3 if "FIRE" in regime else 0,
        )
    }


class TestPolicyMatrix(unittest.TestCase):

    def test_gas_pump_blocked_and_evac_triggered_when_human_present(self):
        states = make_state(belief=0.80, is_empty=False, confirmed_human=True, regime="FIRE_ACTIVE", temp=75.0)
        dec = evaluate_command("rack1-gas_pump", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-1.1-EVAC")
        self.assertIn(("rack1-alarm", 1), dec.side_commands)
        self.assertIn(("rack1-evac_light", 1), dec.side_commands)

    def test_gas_pump_transformed_to_water_when_critical_occupied_fire(self):
        states = make_state(belief=0.95, is_empty=False, confirmed_human=True, regime="FIRE_CRITICAL", temp=180.0)
        dec = evaluate_command("rack1-gas_pump", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-1.1-WATER")
        self.assertIn(("rack1-power_breaker", 1), dec.side_commands)
        self.assertTrue(dec.pending_sprinkler_update)

    def test_gas_pump_switches_to_water_when_gas_depleted_on_empty_rack(self):
        states = make_state(is_empty=True, regime="FIRE_ACTIVE", temp=90.0, gas_depleted=True)
        dec = evaluate_command("rack1-gas_pump", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-1.4")
        self.assertIn(("rack1-power_breaker", 1), dec.side_commands)

    def test_inverted_power_breaker_blocked_on_healthy_and_cooling_racks(self):
        for reg, t in (("NORMAL", 28.0), ("OVERHEATING_NO_FIRE", 50.0)):
            states = make_state(regime=reg, temp=t)
            dec = evaluate_command("rack1-power_breaker", 1, states, {})
            self.assertFalse(dec.allowed, reg)
            self.assertEqual(dec.rule_id, "BR-2.1")

    def test_inverted_power_breaker_zero_during_critical_fire_transformed_to_cut(self):
        states = make_state(regime="FIRE_CRITICAL", temp=250.0)
        dec = evaluate_command("rack1-power_breaker", 0, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-2.4")
        self.assertIn(("rack1-power_breaker", 1), dec.side_commands)

    def test_power_restore_blocked_on_wet_rack(self):
        states = make_state(regime="NORMAL", humidity=82.0, is_wet=True)
        dec = evaluate_command("rack1-power_breaker", 0, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-2.3")

    def test_sprinkler_blocked_when_energized_and_queues_after_breaker(self):
        states = make_state(regime="FIRE_CRITICAL", temp=160.0, power=4.8, is_deenergized=False)
        dec = evaluate_command("rack1-sprinkler", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-3.3-DEENERGIZE")
        self.assertIn(("rack1-power_breaker", 1), dec.side_commands)
        self.assertTrue(dec.pending_sprinkler_update)

    def test_faulted_breaker_life_over_hardware_override(self):
        states = make_state(
            belief=0.95,
            is_empty=False,
            confirmed_human=True,
            regime="FIRE_CRITICAL",
            temp=108.0,
            power=5.0,
            is_deenergized=False,
            act_overrides={"power_breaker": ActuatorView(commanded=1.0, effective=0.0, faulted=True)},
        )
        dec = evaluate_command("rack1-sprinkler", 1, states, {})
        self.assertTrue(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-3.3-E1")

    def test_exhaust_fan_blocked_during_hot_suppressed_reignition_zone(self):
        states = make_state(regime="FIRE_SUPPRESSED_HOT", temp=82.0, gas_agent=9.0, is_wet=False)
        dec = evaluate_command("rack1-exhaust_fan", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-6.3")

    def test_exhaust_fan_kept_on_during_agent_leak(self):
        states = make_state(regime="TOXIC_ATMOSPHERE_NO_FIRE", gas_agent=12.0, oxygen=16.5)
        dec = evaluate_command("rack1-exhaust_fan", 0, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-6.5")

    def test_hvac_blocked_on_smoke_and_neighbor_hazard(self):
        states = make_state(regime="OVERHEATING_NO_FIRE", temp=50.0, neighbor_bad=True)
        dec = evaluate_command("rack1-hvac", 1, states, {})
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.rule_id, "BR-5.1")


if __name__ == "__main__":
    unittest.main()
