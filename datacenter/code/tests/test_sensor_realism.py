from controller.DataCenterModel import DataCenter
from controller.SimulationEngine import DependencyMatrix, SimulationEngine
from controller.EventEngine import FireStateMachine
from controller.Controller import SensorController
from controller import DeviceCatalog
import math
import random


def make(racks=1, seed=42):
    """An engine and a plant state drawn from ``seed``."""
    engine = SimulationEngine(DataCenter(racks=racks))
    return engine, engine.new_plant_state(seed)


def test_directional_airflow_survives_without_diffusion():
    engine, plant = make()
    engine._diffusion_matrix = DependencyMatrix()
    engine._airflow_edges = [("rack1-bottom-smoke", "rack1-top-smoke", 0.2)]
    result = engine.evolve_step(
        plant, {"rack1-bottom-smoke": 10.0, "rack1-top-smoke": 0.0}, {}, {}
    )
    assert abs(result["rack1-top-smoke"] - 2.0 * math.exp(-0.012)) < 0.001


def test_baselines_are_seeded_and_position_specific():
    engine, _ = make(racks=2)
    first = dict(engine.new_plant_state(12).baselines)
    assert first["rack1-top-temperature"] > first["rack1-bottom-temperature"]
    assert first["rack1-top-power"] != first["rack2-top-power"]
    assert engine.new_plant_state(12).baselines == first
    assert engine.new_plant_state(13).baselines != first


def test_healthy_start_has_no_transport_transient():
    engine, plant = make(racks=2)
    initial = dict(plant.baselines)
    result = engine.evolve_step(plant, initial, {}, {})
    for name in initial:
        if not name.endswith("-power"):
            assert abs(result[name] - initial[name]) < 0.001


def test_workload_changes_power_before_temperature():
    engine, plant = make()
    initial = dict(plant.baselines)
    plant.racks[1]["workload"] += 3.0
    first = engine.evolve_step(plant, initial, {}, {})
    second = engine.evolve_step(plant, first, {}, {})
    assert first["rack1-top-power"] > initial["rack1-top-power"]
    assert first["rack1-top-temperature"] == initial["rack1-top-temperature"]
    assert second["rack1-top-temperature"] > first["rack1-top-temperature"]


def test_breaker_cuts_power_without_instantly_removing_heat():
    engine, plant = make()
    state = dict(plant.baselines)
    state["rack1-top-temperature"] = 150.0
    result = engine.evolve_step(plant, state, {"rack1-power_breaker": 1.0}, {})
    assert result["rack1-top-power"] < state["rack1-top-power"] * 0.1
    assert result["rack1-top-temperature"] > 100.0


def test_ventilation_clears_pollutants_and_hvac_does_not_create_smoke():
    engine, control = make()
    ventilated = engine.new_plant_state(42)
    state = dict(control.baselines)
    state["rack1-top-smoke"] = 30.0
    untreated = engine.evolve_step(control, state, {}, {})
    purged = engine.evolve_step(ventilated, state, {"rack1-exhaust_fan": 1.0}, {})
    assert purged["rack1-top-smoke"] < untreated["rack1-top-smoke"]
    clean = engine.evolve_step(control, dict(control.baselines), {"rack1-hvac": 1.0}, {})
    assert clean["rack1-top-smoke"] == clean["rack1-bottom-smoke"] == 0.0


def test_agent_supply_is_finite_and_residue_persists():
    engine, plant = make()
    state = dict(plant.baselines)
    for _ in range(30):
        state = engine.evolve_step(plant, state, {"rack1-gas_pump": 1.0}, {})
    assert plant.racks[1]["agent_inventory"] == 0.0
    before = state["rack1-bottom-gas_agent"]
    state = engine.evolve_step(plant, state, {}, {})
    assert 0.0 < state["rack1-bottom-gas_agent"] < before


def test_water_damage_and_humidity_persist_after_sprinkler_stops():
    engine, plant = make()
    state = dict(plant.baselines)
    for _ in range(12):
        state = engine.evolve_step(plant, state, {"rack1-sprinkler": 1.0}, {})
    damage = plant.racks[1]["damage"]
    for _ in range(15):
        state = engine.evolve_step(plant, state, {}, {})
    assert plant.racks[1]["wetness"] > 0.4
    assert plant.racks[1]["damage"] >= damage > 0.0
    assert state["rack1-top-humidity"] > engine.baseline_for(plant, "rack1-top-humidity")


def test_sustained_cooling_does_not_reach_sensor_lower_bound():
    engine, plant = make()
    state = dict(plant.baselines)
    for _ in range(200):
        state = engine.evolve_step(plant, state, {"rack1-hvac": 1.0, "rack1-exhaust_fan": 1.0}, {})
    assert state["rack1-top-temperature"] >= engine.baseline_for(plant, "rack1-bottom-temperature") - 1.0


def test_transport_conserves_smoke_without_source_or_decay():
    engine, plant = make(racks=2)
    engine._airflow_edges = [("rack1-top-smoke", "rack2-top-smoke", 0.11)]
    engine._diffusion_matrix = DependencyMatrix()
    state = {"rack1-top-smoke": 20.0, "rack2-top-smoke": 0.0}
    result = engine.evolve_step(plant, state, {}, {})
    assert abs(sum(result.values()) - 20.0 * math.exp(-0.012)) < 0.002


def test_suppression_leaves_smoulder_and_can_reignite_hot_material():
    fire = FireStateMachine(1)
    fire.ignite("manual", False)
    fire.intensity = 0.8
    rng = random.Random(1)
    fire.step(rng, 21.0, 200.0, 10.0, 0.0, True)
    assert fire.phase == "suppressed"
    assert fire.source_terms()["smoke"] > 0.0
    for _ in range(100):
        fire.step(rng, 21.0, 150.0, 0.0, 0.0, True, stored_temperature=200.0)
        if fire.phase == "smouldering":
            break
    assert fire.phase == "smouldering"


def test_suppression_does_not_finish_while_material_is_hot():
    fire = FireStateMachine(1)
    fire.ignite("manual", False)
    rng = random.Random(42)
    for _ in range(40):
        fire.step(rng, 21.0, 30.0, 10.0, 0.0, True, stored_temperature=180.0)
    assert fire.phase == "suppressed"
    for _ in range(60):
        fire.step(rng, 21.0, 30.0, 10.0, 0.0, True, stored_temperature=30.0)
    assert fire.phase == "burnt_out"


def test_catch_fire_range_skips_smouldering_from_ignition_when_hot_enough():
    """At/above CATCH_FIRE_TEMPERATURE_HIGH, an "ignition"-phase rack jumps
    straight to "flaming" once its dwell time is met, never visiting
    "smouldering" at all."""
    fire = FireStateMachine(1)
    fire.ignite("thermal_runaway", False)
    rng = random.Random(7)
    seen_smouldering = False
    for _ in range(10):
        fire.step(rng, 21.0, 300.0, 0.0, 0.0, True)
        if fire.phase == "smouldering":
            seen_smouldering = True
        if fire.phase in {"flaming", "flashover", "suppressed", "burnt_out"}:
            break
    assert fire.phase == "flaming"
    assert not seen_smouldering


def test_catch_fire_range_advances_smouldering_without_full_oxygen():
    """At/above CATCH_FIRE_TEMPERATURE_HIGH, a "smouldering" rack advances to
    "flaming" even below OXYGEN_GROWTH, which the pre-existing oxygen-gated
    path alone requires."""
    fire = FireStateMachine(1)
    fire.ignite("thermal_runaway", False)
    rng = random.Random(7)
    for _ in range(20):
        fire.step(rng, 21.0, 50.0, 0.0, 0.0, True)
        if fire.phase == "smouldering":
            break
    assert fire.phase == "smouldering"
    # Above OXYGEN_SUSTAIN (12.0) so it does not self-extinguish, but below
    # OXYGEN_GROWTH (16.0) so the pre-existing path alone would never advance.
    for _ in range(20):
        fire.step(rng, 14.0, 300.0, 0.0, 0.0, True)
        if fire.phase == "flaming":
            break
    assert fire.phase == "flaming"


def test_oxygen_starvation_still_suppresses_even_in_the_catch_fire_range():
    """The catch-fire range does not bypass the existing suppression check:
    starving a smouldering rack of oxygen still self-extinguishes it, no
    matter how hot it is."""
    fire = FireStateMachine(1)
    fire.ignite("thermal_runaway", False)
    rng = random.Random(7)
    for _ in range(20):
        fire.step(rng, 21.0, 50.0, 0.0, 0.0, True)
        if fire.phase == "smouldering":
            break
    assert fire.phase == "smouldering"
    fire.step(rng, 5.0, 300.0, 0.0, 0.0, True)
    assert fire.phase == "suppressed"


def test_breaker_does_not_erase_burning_fuel():
    fire = FireStateMachine(1)
    fire.ignite("electrical_overload", True)
    for _ in range(5):
        fire.step(random.Random(2), 21.0, 100.0, 0.0, 0.0, False)
    assert fire.source_terms()["smoke"] > 0.0
    assert 0.0 < fire.fuel_remaining < 100.0


def test_sensor_response_is_slower_than_truth_and_quantized(monkeypatch):
    monkeypatch.setattr(DeviceCatalog, "SENSOR_MISSING_PROBABILITY", 0.0)
    monkeypatch.setattr(DeviceCatalog, "SENSOR_STALE_PROBABILITY", 0.0)
    engine, plant = make()
    name = "rack1-top-temperature"
    baseline = engine.baseline_for(plant, name)
    measured = engine.measure_sensor(plant, name, 100.0, random.Random(1))
    assert baseline < measured < 100.0
    assert abs(measured * 10 - round(measured * 10)) < 0.0001


def test_missing_and_stale_readings_retain_value_with_age(monkeypatch):
    engine, plant = make()
    name = "rack1-top-oxygen"
    rng = random.Random(2)
    good = engine.measure_sensor(plant, name, 21.0, rng, sample_tick=0)
    monkeypatch.setattr(DeviceCatalog, "SENSOR_MISSING_PROBABILITY", 1.0)
    assert engine.measure_sensor(plant, name, 0.0, rng, sample_tick=1) == good
    assert engine.measurement_quality(plant, name) == {"status": "missing", "sample_tick": 0, "age_seconds": 1}
    monkeypatch.setattr(DeviceCatalog, "SENSOR_MISSING_PROBABILITY", 0.0)
    monkeypatch.setattr(DeviceCatalog, "SENSOR_STALE_PROBABILITY", 1.0)
    assert engine.measure_sensor(plant, name, 0.0, rng, sample_tick=10) == good
    assert engine.measurement_quality(plant, name)["status"] == "stale"
    monkeypatch.setattr(DeviceCatalog, "SENSOR_STALE_PROBABILITY", 0.0)
    assert engine.measure_sensor(plant, name, 0.0, rng, sample_tick=20) < good
    assert engine.measurement_quality(plant, name)["age_seconds"] == 0


def test_sensor_characteristics_and_physics_reset_reproducibly():
    controller = SensorController(DataCenter(racks=1))
    controller.reset(seed=25, events=False)
    initial = controller.get_readings()
    controller.tick(steps=8)
    trace = controller.simulation_state()
    controller.reset(seed=25, events=False)
    assert controller.get_readings()["readings"] == initial["readings"]
    controller.tick(steps=8)
    repeat = controller.simulation_state()
    assert repeat["state"] == trace["state"]
    assert repeat["physical_state"] == trace["physical_state"]


def test_polling_does_not_advance_workload_or_sensor_characteristics():
    quiet = SensorController(DataCenter(racks=1))
    polled = SensorController(DataCenter(racks=1))
    for controller in (quiet, polled):
        controller.reset(seed=25, events=False)
    for _ in range(5):
        for _ in range(10):
            polled.get_readings()
            polled.list_sensors()
        quiet.tick()
        polled.tick()
    assert quiet.simulation_state()["state"] == polled.simulation_state()["state"]
    assert quiet.simulation_state()["physical_state"] == polled.simulation_state()["physical_state"]


def test_clean_smoke_has_a_detection_floor():
    engine, plant = make()
    assert engine.measure_sensor(plant, "rack1-top-smoke", 0.0, random.Random(5), sample_tick=0) == 0.0


def test_hypoxia_persists_without_purge():
    engine, plant = make()
    state = dict(plant.baselines)
    state["rack1-top-oxygen"] = state["rack1-bottom-oxygen"] = 12.0
    for _ in range(20):
        state = engine.evolve_step(plant, state, {}, {})
    assert state["rack1-top-oxygen"] < 14.0


def test_buoyant_and_corridor_transport_remain_directional():
    engine, plant = make()
    engine._diffusion_matrix = DependencyMatrix()
    state = {"rack1-top-smoke": 10.0, "rack1-bottom-smoke": 10.0}
    result = engine.evolve_step(plant, state, {}, {})
    assert result["rack1-top-smoke"] > result["rack1-bottom-smoke"]


def test_intervention_off_leaves_residual_heat_and_agent():
    engine, untreated = make()
    treated = engine.new_plant_state(42)
    initial = dict(untreated.baselines)
    initial["rack1-top-temperature"] = 180.0
    initial["rack1-bottom-temperature"] = 120.0
    control = dict(initial)
    treatment = dict(initial)
    for _ in range(10):
        control = engine.evolve_step(untreated, control, {}, {})
        treatment = engine.evolve_step(treated, treatment, {"rack1-gas_pump": 1.0}, {})
    assert treatment["rack1-top-temperature"] < control["rack1-top-temperature"]
    treatment = engine.evolve_step(treated, treatment, {}, {})
    assert treatment["rack1-bottom-gas_agent"] > 8.0
    assert engine.rack_physics(treated, 1)["stored_temperature"] > engine.baseline_for(treated, "rack1-top-temperature")
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=784b124d344b7f4316b5171f2df80b96ed6231237274a91fb06680478903eb8263e1128ae4fa0e422f4dd8cdde32c640d87856f693cd8c62c8c821f935594d2a sig=nd7YTkrjaUWiMB78KH2WcQ9894jpK2qInTeterr0G123/VWLYzyvfFVkiAOmxBuITyEGsY9izwb/2DLkT3Q9A9ZphIDPs2UXP+iQoxXetd+aFDpvcMygzpvOoFDgGNj2n7gLBSp0ML0jq3jgrj/bh/px2KckfFszxRHYrr/T6276BFo7FXFJMso5rBcwspf1+CBEdFIe0Od7JdvuWeqj417e1/7wg4L8si+04N0tB3JEF1zK+qAaAgif6gU2eT05w4YUNoob8R8afzNOE0MvL08tYpxJJAI+BuHmCCrzFXFYwMLdlFJh5TN119YmxmnbB2mMMDp8cD2eJKHP09VZjXEpxIzWUAlUtS1aXocal5vYtMHuANLmczQJyoMtbwb9BrESxrNkwSo+sevpMytx4jYcw/hsUbSZ9rWGEhRcEsCOIVkeoETxDDUjQDdYL2nNPbIPQswDo1ZoQnPKQIS7wtDbVABr2LnRdT15Eq4I3riV62jwR/AsRu/qMUG5gOEbXf81IZVxfHNWo9XDG0gs/DqFBJ4ZlWtMiUlaFuOn2aoMfKaUcuqWoB/FA1i229fBEDgqnM+3s5KckZ7FDPfosRheXS/mkbtFaQhp7Q15shlStWN6H0AY6VDP6EZG9z2l8klv6PsUMwNTnrne3FaY45U5z/khsMgk/O+6ZEoagj6oCtan9uf/GJNa7+21f2pcXkAD18aCd3zxWCu9ItskmTiMn4VcOCJrCpmFacrtzcWTYrZTOW7E99LXUNgxCtFisuxi8b6EUn+/hUX2TXMq0foEihLOAYOO61WRmgTYnlx6tOjH0c9ZIOOUnp0SxJOV6Mn7FV2o2Yt8EcvMjkTEn+d0BKc874P+Mx/zpp5PsituXNHVi8GYp+fA77V1uUzYUayYIfeDiWc+3OqfZzArXgWsQcwUVT8LyGVJgbcSgrOiR6CkgEVk5OsXVWi2OCyieZVMlsD1y4nCL8+l8TEX8ww3a3rUut5hdUUcqrIXz68EH4NYcAg81SD+HlAv7E9QttBeC0fnb5EssJBHMvO19p2XwlFhhJ8f23PhihRBbf7zkVsH1pwyTC9pe4HhM2zztxS9R1r4js3Eyx81Ce2wAzoApMWACtvcR1y+HWQhMYnf2bMGHsZp6p5BQO4fiKJY2reqSxEwNZG+wU8kZkz966a2h0KGNoBqdU/hma3rC153ENwizgULfZjHe0DIxzXLdLw0f6NDjN9WuikMd/oRVJVy414FqvaweM/ZOG79s3SLQyoum2ohClR9oOL0wn+ITDNVynD5M28/sXTrZrgNU6gWW9DfQolgzYiF+xo7HdpQcVwP2sWMxHYdPggjmbswPi2JW7OtF4oC1QX8pXr+eQ==
