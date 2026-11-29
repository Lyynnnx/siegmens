import copy
import dataclasses
import hashlib
import json
import random
from typing import Any

import pytest

from controller.DataCenterModel import DataCenter
from controller.SimulationEngine import DependencyMatrix, SimulationEngine
from threading_helpers import aggressive_thread_switching, run_threads

# Fingerprint of the scenario below, recorded with the sensor and recovery
# realism physics (lauras-part, ad80d9a). Moving the physics' memory out of the
# engine into a PlantState did not change a single number. Updated when
# true-gas diffusion (oxygen, co2, gas_agent) was made to react to local
# HVAC/airflow intensity: rack2-hvac=1.0 in this scenario now damps the
# gradient-driven mixing of the directly-perturbed oxygen sensor. Updated
# again when gas_pump's gas_agent discharge gain was raised from 6.0 to
# 20.0 %/s (DeviceCatalog.py) so a suppression discharge displaces oxygen
# and reaches the agent-based fire-suppression threshold noticeably faster;
# rack2-gas_pump=1.0 in this scenario is directly affected.
GOLDEN_DIGEST = "e44e4a5dd2a3b43136c6b1445e77e8de26f31ff893ad84ec129141955f372257"


def build(racks=2, profile="realistic"):
    datacenter = DataCenter(team_id=1, racks=racks, servers_per_rack=1)
    engine = SimulationEngine(datacenter, profile=profile)
    plant = engine.new_plant_state(42)
    state = {node.name: engine.baseline_for(plant, node.name) for node in datacenter.sensor_nodes()}
    return engine, plant, state


def plant_snapshot(engine, plant):
    """Everything a plant state remembers, as comparable plain data."""
    return (
        engine.physical_state(plant),
        copy.deepcopy(plant.sensors),
        dict(plant.baselines),
        [rng.getstate() for rng in (
            plant.rng_workload, plant.rng_calibration, plant.rng_drift, plant.rng_sensor_faults,
        )],
    )


def scenario_digest():
    """Run a fixed, seeded simulation and fingerprint every number it produces."""
    engine, plant, state = build(racks=3)
    actuators = {"rack1-alarm": 1.0, "rack2-gas_pump": 1.0, "rack2-hvac": 1.0, "rack3-sprinkler": 0.5}
    occupancy = {1: 1.0, 2: 0.4, 3: 0.0}
    state.update(engine.propagate_update(plant, "rack1-top-temperature", 180.0, state))
    state.update(engine.propagate_update(plant, "rack2-bottom-oxygen", 12.0, state))
    rng = random.Random(7)
    measured = []
    for _ in range(25):
        state = engine.evolve_step(plant, state, actuators, occupancy)
        measured.append(engine.measure_sensor(plant, "rack1-top-temperature", state["rack1-top-temperature"], rng))
    text = json.dumps({"state": state, "measured": measured}, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestBehaviourIsUnchanged:

    def test_fixed_scenario_reproduces_the_recorded_numbers(self):
        assert scenario_digest() == GOLDEN_DIGEST

    def test_realism_presets_keep_their_values(self):
        expected = {
            "conservative": (0.6, -1, 0.9, 0.75, 0.75, 0.8),
            "realistic": (1.0, 0, 1.0, 1.0, 1.0, 1.0),
            "harsh": (1.7, 1, 1.15, 1.3, 1.2, 1.25),
        }
        actual = {
            name: tuple(dataclasses.asdict(preset).values())
            for name, preset in SimulationEngine.PROFILE_PRESETS.items()
        }

        assert actual == expected

    def test_unknown_profile_falls_back_to_realistic(self):
        engine, *_ = build(profile="nonsense")

        assert engine.profile_name() == "realistic"

    def test_unknown_sensor_type_uses_the_fallback_values(self):
        engine, *_ = build()

        assert engine.default_value_for_sensor("rack1-top-unknown") == 0.0
        assert engine.clamp("rack1-top-unknown", 1e15) == 1e12
        assert engine.sensor_latency_steps("rack1-top-unknown") == 0

    def test_names_are_parsed_or_rejected(self):
        assert SimulationEngine.parse_sensor_name("rack2-top-oxygen") == (2, "top", "oxygen")
        assert SimulationEngine.parse_sensor_name("nonsense") == (None, None, None)
        assert SimulationEngine.parse_sensor_name("rackX-top-oxygen") == (None, None, None)
        assert SimulationEngine.parse_actuator_name("rack3-gas_pump") == (3, "gas_pump")
        assert SimulationEngine.parse_actuator_name("nonsense") == (None, None)


class TestEngineIsSideEffectFree:

    def test_propagate_update_does_not_modify_its_state(self):
        engine, plant, state = build()
        source = "rack1-top-temperature"
        with_default = dict(state)
        del state[source]
        before = dict(state)
        plant_before = plant_snapshot(engine, plant)

        updates = engine.propagate_update(plant, source, 100.0, state)

        assert state == before
        assert plant_snapshot(engine, plant) == plant_before
        assert updates == engine.propagate_update(plant, source, 100.0, with_default)

    def test_evolve_step_does_not_modify_its_inputs(self):
        engine, plant, state = build()
        actuators = {"rack1-alarm": 1.0, "rack1-gas_pump": 1.0}
        occupancy = {1: 1.0, 2: 0.0}
        before = (dict(state), dict(actuators), dict(occupancy))

        result = engine.evolve_step(plant, state, actuators, occupancy)

        assert (state, actuators, occupancy) == before
        assert result is not state

    def test_evolve_step_is_deterministic_for_equal_plant_states(self):
        engine, plant, state = build()
        twin = engine.new_plant_state(42)

        assert engine.evolve_step(plant, state, {}, {}) == engine.evolve_step(twin, state, {}, {})


class TestStateLivesInThePlant:
    """The engine remembers nothing; what the physics remembers is in the PlantState it is given."""

    def test_the_same_seed_gives_the_same_plant_state(self):
        engine, plant, _ = build()

        assert plant_snapshot(engine, engine.new_plant_state(42)) == plant_snapshot(engine, plant)
        assert engine.new_plant_state(43).baselines != plant.baselines

    def test_a_step_advances_only_the_plant_it_was_given(self):
        engine, plant, state = build()
        other = engine.new_plant_state(42)
        other_before = plant_snapshot(engine, other)
        plant_before = plant_snapshot(engine, plant)

        engine.evolve_step(plant, state, {"rack1-sprinkler": 1.0}, {})

        assert plant_snapshot(engine, other) == other_before
        assert plant_snapshot(engine, plant) != plant_before

    def test_the_same_inputs_give_different_results_as_the_plant_ages(self):
        engine, plant, state = build()

        first = engine.evolve_step(plant, state, {}, {})
        second = engine.evolve_step(plant, state, {}, {})

        assert first != second

    def test_a_copy_of_the_plant_replays_the_same_future(self):
        engine, plant, state = build()
        engine.evolve_step(plant, state, {"rack1-gas_pump": 1.0}, {})
        replay = copy.deepcopy(plant)

        assert engine.evolve_step(plant, state, {}, {}) == engine.evolve_step(replay, state, {}, {})
        assert plant_snapshot(engine, plant) == plant_snapshot(engine, replay)


class TestSharedTablesAreReadOnly:

    @pytest.mark.parametrize("table_name", [
        "DEFAULTS", "BOUNDS", "SENSOR_NOISE_SIGMA", "SENSOR_LATENCY_STEPS",
        "RELAXATION", "ACTUATOR_EFFECT_GAIN", "PROFILE_PRESETS",
    ])
    def test_class_level_tables_cannot_be_modified(self, table_name):
        table: Any = getattr(SimulationEngine, table_name)
        key = next(iter(table))

        with pytest.raises(TypeError):
            table[key] = None

    def test_actuator_effects_are_read_only_too(self):
        effects: Any = SimulationEngine.ACTUATOR_EFFECT_GAIN
        first = next(iter(effects.values()))

        with pytest.raises(TypeError):
            first["temperature"] = 99.0

    def test_a_realism_preset_cannot_be_modified(self):
        preset = SimulationEngine.PROFILE_PRESETS["harsh"]

        with pytest.raises(AttributeError):
            setattr(preset, "noise_multiplier", 0.0)

    def test_dependency_matrix_is_read_only_once_frozen(self):
        matrix = DependencyMatrix()
        matrix.add_dependency("a", "b", 0.5)
        matrix.freeze()

        with pytest.raises(RuntimeError):
            matrix.add_dependency("a", "c", 0.5)

        assert matrix.neighbors("a") == (("b", 0.5),)
        assert matrix.neighbors("missing") == ()

    def test_dependency_matrix_ignores_self_edges(self):
        matrix = DependencyMatrix()
        matrix.add_dependency("a", "a", 0.5)

        assert matrix.neighbors("a") == ()


class TestConcurrentUse:

    def test_concurrent_calls_match_the_single_threaded_results(self):
        engine, plant, state = build(racks=3)
        actuators = {"rack1-alarm": 1.0, "rack2-hvac": 1.0}
        occupancy = {1: 1.0, 2: 0.5, 3: 0.0}
        state.update(engine.propagate_update(plant, "rack1-top-temperature", 150.0, state))
        before = dict(state)
        expected_step = engine.evolve_step(engine.new_plant_state(42), state, actuators, occupancy)
        expected_update = engine.propagate_update(plant, "rack2-top-smoke", 70.0, state)
        mismatches = []

        # One engine shared by every thread, a plant state of its own for each call.
        def worker():
            for _ in range(40):
                mine = engine.new_plant_state(42)
                if engine.evolve_step(mine, state, actuators, occupancy) != expected_step:
                    mismatches.append("evolve_step")
                if engine.propagate_update(mine, "rack2-top-smoke", 70.0, state) != expected_update:
                    mismatches.append("propagate_update")

        with aggressive_thread_switching():
            errors = run_threads([worker] * 6, require_overlap=True)

        assert errors == []
        assert mismatches == []
        assert state == before
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=df467f4ebf42f57689ba9a36bf58f5ea486f61715ab0494c6d4e1e34d38a99590e809239d8033767ab8f20826c6d89ebb4744f047a27c709b86064dd47843824 sig=cM5gvzV1PO8rst5Q8UJ/6nbRoy1UQzM4oCvZ7GJ6IVv5+SBvbtMh7tCuo+PqMdh0jt22B5J1WIjwx9+eM2STprcAU07YHtFAnvr6EnWE0nuQELp9x8ooCwyox6ksH3Bmm+GmmCoZQUu3AI5/1UDHQqCDDE2KqURaevtMnC1foF0+XgZWVpJkrnoe07tjsa9wrxZJw7sC5HjIqnWoshecAJo2rII+88sPNPWYun9Zi3XeWAiGOW4DNL0bhoNxBx0tUa6S4gzxN29slpAJxclJIMZTzSO/kPGjpJvCuQh+a54M5zydZy2GYBPrrfcLtwrpCDYW1Ie+nroa8ciBMUcQtA8uFfUQJ3A5lGJedMg0hTGnX+N4ujk8I67o2D7U9r3e7+wkIJFeRzzsgOH7gv4LSrFo1fw0zHT4uoKiq+RHF4/aMweJouxlnBjepipb4XZ/oPMTMkSo5Vxm3Pb5VAeAXeoLJYmUC8MTXv52GXtc5ZjK1ew6kBsyPD4ZaI93AW2cVYvn6SZOOunEsoSL6D3oB8GNpzZs5uvrkmUZp9SYiIk7axNDgcTO3EWjGPWMjrZLR4+0XZ37x7w0zHX5A6Z/omn2jZ9DZd6IxKRKi14bbXhHlHyAnP41fNPfERKaOZ5QeWrL1XsVygSSAjsNHaWVKhwDC5AbZ/7WQzhroDg9HpJeTyzvl+pFVhUy1nPVkt8o1mDw3c1Pw8WJ9+iU9MLSO1CDKlTiXE2q+mpA3/zttKZXdXJ7IKOMFLzARn+x+5494XSbJUie09UIzveSbzJBtg3b6rio7EPn7jX8yflg9yfEh1DEb/Z+srdB+O6dqyESm1po5SbpJTUzKhQzbDt3ZA9a4rlUuz54yh3UjO4YgGC4/EHrInv2XHgUTzVM2S7K8MsK7JKHnwTfegz8ulF2kVfDJckKvqUDHHX9G5Jqa6uTYUW+e99Z0v7pEkx2gLjTsTfOCnTC1Hl70A+fu2pFzBM+CrEL2chyfxiPuizDS4YGCrM9PKRGz3nN2gFJg0kJFw0PVtYos8/Ue84D+KdKEj4louzoHbxgrFz2AH6NbRuQpE/LKmSa0XJa24oKYUHPUmeYwLa82nCHj6V7brihU8DTRQsxQbaoMqznLflPoS4Oj1z8BUFjrkdWHBmFbdND9OFyrWrSyiL6T86mHxWNB/lhuZWyU9Jpa2cTKnpB4mE9bfEXt1n62539ax6ryIbC0z6Wira+xNq4PFT6+hvTpNRCD3xQ2hNL12hvQdM9JhaRfBzEIp0ghGN9m3jU5HV1YgFTf65ugMMxsbMZyphws1K1jMXq34ZQt7KDJuM6m+hBkyVTi8tMqNB6qmYjqr9TvkgVD7Fn8sUOS3rEh2reuw==
