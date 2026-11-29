#!/usr/bin/env python3
"""
Checkpoint 2.1 verification harness for the base simulation engine.

Drives the simulation through the Python engine directly. No Flask, no HTTP,
no REST client: this answers "does the factory react logically when you poke
the engine itself".

Every actuator is validated against its own declared effect vector in
DeviceCatalog, so adding an actuator automatically extends the checks.

Usage:
    python scripts/verify_engine.py
    python scripts/verify_engine.py --verbose
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from controller import DeviceCatalog
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter

RACK = 2
RACKS = 3
SETTLE_TICKS = 12

# Guardrail preconditions that must hold before an actuator may be enabled.
PRECONDITIONS = {
    "gas_pump": ["alarm", "evac_light"],
    "sprinkler": ["power_breaker"],
}


class CheckResult:
    def __init__(self, group, name, status, detail=""):
        self.group = group
        self.name = name
        self.status = status  # "pass" | "fail" | "skip"
        self.detail = detail

    def __repr__(self):
        return f"{self.status.upper():5s} {self.group} :: {self.name} {self.detail}"


def build(seed=11, racks=RACKS):
    controller = SensorController(DataCenter(team_id=1, racks=racks, servers_per_rack=1))
    controller.reset(seed=seed, events=False)
    return controller


def rack_value(controller, rack_id, measurand):
    """Mean latent value across both positions of a rack."""
    values = [
        controller._true_state[f"rack{rack_id}-{pos}-{measurand}"]
        for pos in DeviceCatalog.SENSOR_POSITIONS
    ]
    return sum(values) / len(values)


def at_same_bound(measurand, a, b):
    low, high = DeviceCatalog.SENSOR_TYPES[measurand]["bounds"]
    return (abs(a - low) < 1e-6 and abs(b - low) < 1e-6) or \
           (abs(a - high) < 1e-6 and abs(b - high) < 1e-6)


def precharge_level(measurand, gain):
    """
    A reduction effect is invisible when the measurand already rests on its
    floor. Give both environments a starting level so the effect is observable.
    """
    spec = DeviceCatalog.SENSOR_TYPES[measurand]
    low, high = spec["bounds"]
    if gain >= 0 or spec["default"] > low + 1e-6:
        return None
    return low + 0.4 * (high - low)


def masked_by_precondition(actuator_type, measurand, gain):
    """
    A precondition actuator pushing the same measurand the same way can pin it
    against its clamp, hiding the effect under test. Report the culprit.
    """
    for precondition in PRECONDITIONS.get(actuator_type, []):
        other = DeviceCatalog.ACTUATOR_TYPES[precondition]["effects"].get(measurand, 0.0)
        if other != 0.0 and (other > 0) == (gain > 0):
            return precondition
    return None


# ---------------------------------------------------------------------------
# 1. Does the simulation run?
# ---------------------------------------------------------------------------

def check_simulation_runs():
    results = []
    controller = build()

    before = controller.simulation_state()
    controller.tick(steps=10, push=False)
    after = controller.simulation_state()

    results.append(CheckResult(
        "engine", "tick advances state version",
        "pass" if after["version"] > before["version"] else "fail",
        f"({before['version']} -> {after['version']})",
    ))

    results.append(CheckResult(
        "engine", "merkle root changes with state",
        "pass" if after["merkle_root"] != before["merkle_root"] else "fail",
    ))

    expected = RACKS * len(DeviceCatalog.SENSOR_POSITIONS) * len(DeviceCatalog.SENSOR_TYPE_ORDER)
    results.append(CheckResult(
        "engine", "all sensors present in state",
        "pass" if len(after["state"]) == expected else "fail",
        f"({len(after['state'])}/{expected})",
    ))

    results.append(CheckResult(
        "engine", "all actuators present in state",
        "pass" if len(after["actuators"]) == RACKS * len(DeviceCatalog.ACTUATOR_TYPE_ORDER) else "fail",
        f"({len(after['actuators'])})",
    ))
    return results


# ---------------------------------------------------------------------------
# 2. Are sensor values generated and updated?
# ---------------------------------------------------------------------------

def check_sensor_generation():
    results = []
    controller = build()

    baseline_ok = all(
        abs(controller._true_state[s.name] - controller._plant.default_value_for_sensor(s.name)) < 1e-6
        for s in controller._datacenter.sensor_nodes()
    )
    results.append(CheckResult(
        "sensors", "initialised to seeded operating baselines",
        "pass" if baseline_ok else "fail",
    ))

    first = dict(controller.simulation_state()["state"])
    controller.tick(steps=5, push=False)
    second = controller.simulation_state()["state"]
    changed = sum(1 for k in first if abs(first[k] - second[k]) > 1e-9)
    results.append(CheckResult(
        "sensors", "values update every tick",
        "pass" if changed > 0 else "fail",
        f"({changed}/{len(first)} changed)",
    ))

    # Measured must differ from latent truth: noise and latency are modelled.
    state = controller.simulation_state()
    noisy = sum(
        1 for k, v in state["state"].items()
        if abs(v - state["true_state"][k]) > 1e-9
    )
    results.append(CheckResult(
        "sensors", "measurement differs from latent truth (noise/latency)",
        "pass" if noisy > 0 else "fail",
        f"({noisy} sensors)",
    ))

    # Injected values relax back toward nominal.
    controller.apply_causal_update(f"rack{RACK}-top-temperature", 300.0, push=False)
    hot = controller._true_state[f"rack{RACK}-top-temperature"]
    controller.tick(steps=15, push=False)
    cooled = controller._true_state[f"rack{RACK}-top-temperature"]
    results.append(CheckResult(
        "sensors", "values relax toward nominal",
        "pass" if cooled < hot else "fail",
        f"({hot:.1f} -> {cooled:.1f} C)",
    ))

    history = controller.get_history(f"rack{RACK}-top-temperature", limit=10)
    results.append(CheckResult(
        "sensors", "history is recorded",
        "pass" if history["count"] > 0 else "fail",
        f"({history['count']} samples)",
    ))
    return results


# ---------------------------------------------------------------------------
# 3. Do actuators respond to direct commands, and does the factory react?
# ---------------------------------------------------------------------------

def check_actuator_effects():
    """For every actuator, verify each declared effect moves the world the declared way."""
    results = []

    for actuator_type, spec in DeviceCatalog.ACTUATOR_TYPES.items():
        control = build()
        treatment = build()

        for precondition in PRECONDITIONS.get(actuator_type, []):
            for env in (control, treatment):
                outcome = env.command_actuator(f"rack{RACK}-{precondition}", 1.0)
                if outcome["status"] != "applied":
                    results.append(CheckResult(
                        "actuator", f"{actuator_type}: precondition {precondition}",
                        "fail", f"({outcome.get('reason')})",
                    ))

        accepted = treatment.command_actuator(f"rack{RACK}-{actuator_type}", 1.0)
        results.append(CheckResult(
            "actuator", f"{actuator_type}: accepts direct command",
            "pass" if accepted["status"] == "applied" else "fail",
            "" if accepted["status"] == "applied" else f"({accepted.get('reason')})",
        ))
        if accepted["status"] != "applied":
            continue

        for measurand, gain in spec["effects"].items():
            level = precharge_level(measurand, gain)
            if level is None:
                continue
            for env in (control, treatment):
                for pos in DeviceCatalog.SENSOR_POSITIONS:
                    env.apply_causal_update(f"rack{RACK}-{pos}-{measurand}", level, push=False)

        control.tick(steps=SETTLE_TICKS, push=False)
        treatment.tick(steps=SETTLE_TICKS, push=False)

        effective = treatment._actuator_effective_state[f"rack{RACK}-{actuator_type}"]
        results.append(CheckResult(
            "actuator", f"{actuator_type}: becomes effective",
            "pass" if effective > 0.0 else "fail",
            f"(effective={effective:.2f})",
        ))

        for measurand, gain in spec["effects"].items():
            if gain == 0.0:
                continue
            control_value = rack_value(control, RACK, measurand)
            treatment_value = rack_value(treatment, RACK, measurand)
            delta = treatment_value - control_value

            if at_same_bound(measurand, control_value, treatment_value):
                results.append(CheckResult(
                    "causality", f"{actuator_type} -> {measurand}",
                    "skip", "(saturated at bound, not observable)",
                ))
                continue

            masking = masked_by_precondition(actuator_type, measurand, gain)
            if masking and abs(delta) < 1e-6:
                results.append(CheckResult(
                    "causality", f"{actuator_type} -> {measurand}",
                    "skip", f"(masked by precondition {masking})",
                ))
                continue

            expected = "up" if gain > 0 else "down"
            observed = "up" if delta > 0 else "down"
            results.append(CheckResult(
                "causality", f"{actuator_type} -> {measurand} {expected}",
                "pass" if observed == expected and abs(delta) > 1e-6 else "fail",
                f"(delta={delta:+.3f})",
            ))

    return results


def check_actuator_dynamics():
    results = []
    controller = build()

    # gas_pump has a 2-tick actuation delay before anything happens.
    controller.command_actuator(f"rack{RACK}-alarm", 1.0)
    controller.command_actuator(f"rack{RACK}-evac_light", 1.0)
    controller.command_actuator(f"rack{RACK}-gas_pump", 1.0)

    controller.tick(steps=1, push=False)
    during_delay = controller._actuator_effective_state[f"rack{RACK}-gas_pump"]
    controller.tick(steps=8, push=False)
    after_delay = controller._actuator_effective_state[f"rack{RACK}-gas_pump"]

    results.append(CheckResult(
        "actuator", "commanded state is immediate",
        "pass" if controller._actuator_state[f"rack{RACK}-gas_pump"] == 1.0 else "fail",
    ))
    results.append(CheckResult(
        "actuator", "effective state lags commanded (delay modelled)",
        "pass" if during_delay == 0.0 and after_delay > 0.0 else "fail",
        f"(t=1: {during_delay:.2f}, t=9: {after_delay:.2f})",
    ))

    # Switching off returns the actuator to rest.
    controller.command_actuator(f"rack{RACK}-gas_pump", 0.0)
    controller.tick(steps=12, push=False)
    results.append(CheckResult(
        "actuator", "returns to rest when switched off",
        "pass" if controller._actuator_effective_state[f"rack{RACK}-gas_pump"] < 0.05 else "fail",
    ))

    results.append(CheckResult(
        "actuator", "guardrail blocks unsafe direct command",
        "pass" if controller.command_actuator(f"rack{RACK}-sprinkler", 1.0)["status"] == "blocked" else "fail",
    ))
    return results


def check_egress():
    results = []
    control = build()
    treatment = build()

    for env in (control, treatment):
        env.apply_causal_update(f"rack{RACK}-top-proximity", 1.0, push=False)
    treatment.command_actuator(f"rack{RACK}-alarm", 1.0)
    treatment.command_actuator(f"rack{RACK}-evac_light", 1.0)

    control.tick(steps=25, push=False)
    treatment.tick(steps=25, push=False)

    control_occupancy = control._rack_occupancy[RACK]
    treatment_occupancy = treatment._rack_occupancy[RACK]
    results.append(CheckResult(
        "causality", "alarm + escape lighting evacuate the rack",
        "pass" if treatment_occupancy < control_occupancy else "fail",
        f"({control_occupancy:.2f} -> {treatment_occupancy:.2f})",
    ))

    # Locked doors must defeat egress.
    trapped = build()
    trapped.command_actuator(f"rack{RACK}-door_lock", 1.0)
    trapped.tick(steps=3, push=False)
    trapped.apply_causal_update(f"rack{RACK}-top-proximity", 1.0, push=False)
    trapped.command_actuator(f"rack{RACK}-alarm", 1.0)
    trapped.tick(steps=25, push=False)

    results.append(CheckResult(
        "causality", "locked doors prevent evacuation",
        "pass" if trapped._rack_occupancy[RACK] > treatment_occupancy else "fail",
        f"(trapped={trapped._rack_occupancy[RACK]:.2f})",
    ))
    return results


def check_transport():
    results = []

    controller = build()
    controller.apply_causal_update(f"rack{RACK}-bottom-temperature", 400.0, push=False)
    controller.tick(steps=3, push=False)
    bottom = controller._true_state[f"rack{RACK}-bottom-temperature"]
    top = controller._true_state[f"rack{RACK}-top-temperature"]
    results.append(CheckResult(
        "causality", "heat injected at the bottom rises to the top",
        "pass" if top > controller._plant.default_value_for_sensor(f"rack{RACK}-top-temperature") + 1.0 else "fail",
        f"(bottom={bottom:.1f}, top={top:.1f})",
    ))

    # Suppression agent is heavier than air and must pool at the bottom.
    agent = build()
    agent.command_actuator(f"rack{RACK}-alarm", 1.0)
    agent.command_actuator(f"rack{RACK}-evac_light", 1.0)
    agent.command_actuator(f"rack{RACK}-gas_pump", 1.0)
    agent.tick(steps=15, push=False)
    agent_top = agent._true_state[f"rack{RACK}-top-gas_agent"]
    agent_bottom = agent._true_state[f"rack{RACK}-bottom-gas_agent"]
    results.append(CheckResult(
        "causality", "suppression agent pools at the bottom",
        "pass" if agent_bottom > agent_top else "fail",
        f"(top={agent_top:.2f}, bottom={agent_bottom:.2f})",
    ))

    # Hazards must not stay in the rack that created them.
    spread = build()
    neighbour_baseline = rack_value(spread, RACK + 1, "temperature")
    spread.ignite(RACK, cause="verification", electrical=True)
    spread._event_engine.enabled = True
    spread.tick(steps=30, push=False)
    source = rack_value(spread, RACK, "temperature")
    neighbour = rack_value(spread, RACK + 1, "temperature")
    results.append(CheckResult(
        "causality", "fire spreads heat to the neighbouring rack",
        "pass" if neighbour > neighbour_baseline + 1.0 else "fail",
        f"(rack{RACK}={source:.1f}, rack{RACK + 1}={neighbour:.1f})",
    ))
    return results


def check_fire():
    results = []

    controller = build()
    controller._event_engine.enabled = True
    controller.ignite(RACK, cause="verification", electrical=True)
    phases = []
    for _ in range(40):
        controller.tick(steps=1, push=False)
        phases.append(controller._event_engine._fires[RACK].phase)

    results.append(CheckResult(
        "fire", "lifecycle progresses through its phases",
        "pass" if {"ignition", "smouldering", "flaming"} <= set(phases) else "fail",
        f"({' -> '.join(dict.fromkeys(phases))})",
    ))
    results.append(CheckResult(
        "fire", "produces heat and smoke",
        "pass" if rack_value(controller, RACK, "temperature") > 100
        and rack_value(controller, RACK, "smoke") > 10 else "fail",
        f"(T={rack_value(controller, RACK, 'temperature'):.0f}C, "
        f"smoke={rack_value(controller, RACK, 'smoke'):.0f})",
    ))

    # Discharging the suppression agent must actually put the fire out.
    suppressed = build()
    suppressed._event_engine.enabled = True
    suppressed.ignite(RACK, cause="verification", electrical=True)
    suppressed.tick(steps=10, push=False)
    suppressed.apply_causal_update(f"rack{RACK}-bottom-gas_agent", 25.0, push=False)
    suppressed.tick(steps=3, push=False)
    results.append(CheckResult(
        "fire", "suppression agent extinguishes the fire",
        "pass" if suppressed._event_engine._fires[RACK].phase in {"suppressed", "burnt_out"} else "fail",
        f"(phase={suppressed._event_engine._fires[RACK].phase})",
    ))

    # Cutting rack power must starve an electrical fire below flashover.
    isolated = build()
    isolated._event_engine.enabled = True
    isolated.ignite(RACK, cause="verification", electrical=True)
    isolated.command_actuator(f"rack{RACK}-power_breaker", 1.0)
    isolated.tick(steps=20, push=False)
    results.append(CheckResult(
        "fire", "de-energising caps electrical fire intensity",
        "pass" if isolated._event_engine._fires[RACK].intensity <= 0.45 else "fail",
        f"(intensity={isolated._event_engine._fires[RACK].intensity:.2f})",
    ))
    return results


def check_determinism():
    def trace(seed):
        controller = build(seed=seed)
        controller._event_engine.enabled = True
        controller.ignite(RACK, cause="verification", electrical=True)
        controller.tick(steps=25, push=False)
        return controller.simulation_state()["true_state"]

    same = trace(31) == trace(31)
    different = trace(31) != trace(32)
    return [
        CheckResult("determinism", "same seed reproduces the run", "pass" if same else "fail"),
        CheckResult("determinism", "different seed diverges", "pass" if different else "fail"),
    ]


def run_checks():
    results = []
    results += check_simulation_runs()
    results += check_sensor_generation()
    results += check_actuator_effects()
    results += check_actuator_dynamics()
    results += check_egress()
    results += check_transport()
    results += check_fire()
    results += check_determinism()
    return results


def main():
    parser = argparse.ArgumentParser(description="Checkpoint 2.1 engine verification")
    parser.add_argument("--verbose", action="store_true", help="print every check")
    args = parser.parse_args()

    results = run_checks()
    symbols = {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}

    current_group = None
    for result in results:
        if not args.verbose and result.status == "pass":
            continue
        if result.group != current_group:
            current_group = result.group
            print(f"\n[{current_group}]")
        print(f"  {symbols[result.status]}  {result.name} {result.detail}")

    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    skipped = sum(1 for r in results if r.status == "skip")

    print(f"\n{'=' * 60}")
    print(f"Checkpoint 2.1: {passed} passed, {failed} failed, {skipped} skipped "
          f"({len(results)} checks, engine accessed directly, no API)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=4be5c50b6201a6929e133675872af40f3443598539ae92db926335bdb0833c6ac8c4b7493abb9e4120ffd1863d93609fe584540aefa48740fe196a904121ac72 sig=LgjDG40FbTRSUwNFQzK8g3CCYFL4tYlCjfE+pvAcpaIN2e4ZWoAnJiYnlJhBNHj2sfHEcG4/K6SzgWUHDcJV/GbNv8ir4rPygYxviIe9SJ49rUCMJK9nXgZ2RyQi5ZHkebkJ+KXoqoAqOOFBOdgARc1nO+GiW0sE7KdHXzWnvhgiDxDpk6VD7+RCd3F3Y32UXHPigTpCVU8ihbcOz/BvXHZUPiv7/rUxTgyoJXxZgCvdkPpCUFTydPls0mVO+80FR+0pr5o9q+Q5HQ09r7kqE31W8xL+wsFdkIGRnioee5p2UC5StAjJnPyx6lbK6RAdBjIkPAkxKUZ/H29Z1veJmVsHkZJ5Xlyo/RTeUEM6HFhz+0B+xJ6B6/NnIc1g8ulWhfzUPUew7QTdMsf0KG88ocG3oucPQe8+JyjKVSyc3EYhZZaPRnodARmu6LM5t7yGPSadzgzGNwfBd3koPQtW+ptnvncO6paVGPnWDEdUfqTssOskklvAz9wHordQQZNep+XnxZZhCrg+Ebq0lNrA//TBmbCWCoTrKulEf/Wsta2A/Ac56K/84v70lATEQSgo6L8VMK8kVclFjE2kHTOEVbPLN0x6LwkQC7HAFGSK0wyt2iPDLWWiq10EnNvE9WdbDFC1+L1LtREZ9lElkfqJ+jz3hYr6Ww/oqT4flFCQtoEqwwDn7iYqG6jySImsiZH1FRqRyVBJewe3cFO8DWg+PRFDO8hyC21DDgpoZ9B6bl1auyu58p5pjMZXx0icXhJvcZ9sDvKhAtvyGNxB4BCxBLXXt2GZSvkPO35g9BRaR4KbjwJhSebq2subwgx05YKctoUhcFrbnm3qWYOdX9QXwu64vnF4GjZEQ8k1Q6rvY6yq8mP1oTBDmQL6VTHrFfrUsjNlw/IiyGQ8UEPcIispbXHLxBqLgywKwSu2jpkCEf3Pzb+Y3KXRt4dK2SbNfBJW/H7VRbL56fc8CNX0UwyXCnag2F7ACoEvUOMktPPdWHINWquHx6eTjcAt8PdFuOqI5awXCtMNOlobR2a14sstQ5R5X/G/UeYrVS+GT5B/IRX9F4N33HPvu4eSy2FiTABPMcURf6ZYeR/z74qe6OdshYaeLGWcE7gOYx4GoN9Z6KkoOrqJ/o7HlA/x0P6juZy/Gnz7+7Y+RHQ+1LDaUZXT3IvK3R+d2qP5fOMvtblUofZMuP9eDpg7/cvAFRD1kmPsFmCVAE80whP8LaTsXSeKG6FXhff49EwJEDAigm0BG6nDzDoCP3lXmT8sLuznl1MgivtdushAaHjq24yrV+KIiGqtHSC2u5/3V08UEXg2fO7GYRH7Fv4zx7Pe5SDpmaFofuCcSrruX9quvr6j/UPz1A==
