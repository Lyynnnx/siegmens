"""PlantStateGuard: a PlantState together with the lock that protects it."""

import random
import threading

from controller.DataCenterModel import DataCenter
from controller.PlantState import PlantStateGuard
from controller.SimulationEngine import SimulationEngine
from threading_helpers import aggressive_thread_switching, run_threads

NAME = "rack1-top-temperature"


def make(racks=3, seed=42):
    engine = SimulationEngine(DataCenter(team_id=1, racks=racks, servers_per_rack=1))
    return engine, PlantStateGuard(engine, seed)


def true_state_of(guard, engine):
    return {node.name: guard.default_value_for_sensor(node.name) for node in engine._datacenter.sensor_nodes()}


def all_pumps(racks):
    return {f"rack{rack}-gas_pump": 1.0 for rack in range(1, racks + 1)}


class TestGuardMatchesTheEngine:

    def test_every_operation_gives_what_the_engine_gives_on_the_same_state(self):
        engine, guard = make()
        plant = engine.new_plant_state(42)
        state = true_state_of(guard, engine)
        actuators = {"rack1-sprinkler": 1.0, "rack2-gas_pump": 1.0}
        occupancy = {1: 1.0, 2: 0.0, 3: 0.0}

        assert guard.default_value_for_sensor(NAME) == engine.baseline_for(plant, NAME)
        assert guard.propagate_update(NAME, 120.0, state) == engine.propagate_update(plant, NAME, 120.0, state)
        for _ in range(5):
            assert guard.evolve_step(state, actuators, occupancy) == engine.evolve_step(plant, state, actuators, occupancy)
        rng_a, rng_b = random.Random(3), random.Random(3)
        assert guard.measure_sensor(NAME, 40.0, rng_a, 5) == engine.measure_sensor(plant, NAME, 40.0, rng_b, 5)
        guard.prime_sensor_response(NAME, 30.0)
        engine.prime_sensor_response(plant, NAME, 30.0)
        assert guard.measurement_quality(NAME) == engine.measurement_quality(plant, NAME)
        assert guard.physical_state() == engine.physical_state(plant)
        assert guard.rack_physics(2) == engine.rack_physics(plant, 2)

    def test_an_unknown_rack_has_no_physics(self):
        _, guard = make()

        assert guard.rack_physics(99) is None

    def test_reset_replaces_the_state_with_a_fresh_one(self):
        engine, guard = make()
        state = true_state_of(guard, engine)
        fresh = guard.physical_state()
        guard.evolve_step(state, all_pumps(3), {})
        assert guard.physical_state() != fresh

        guard.reset(42)

        assert guard.physical_state() == fresh

    def test_a_different_seed_gives_different_baselines(self):
        engine, guard = make()
        before = guard.default_value_for_sensor("rack1-top-power")

        guard.reset(43)

        assert guard.default_value_for_sensor("rack1-top-power") != before


class TestGuardHandsOutCopies:

    def test_changing_a_returned_snapshot_does_not_change_the_state(self):
        _, guard = make()
        snapshot = guard.physical_state()
        snapshot["rack1"]["workload"] = 999.0
        one_rack = guard.rack_physics(1)
        one_rack["wetness"] = 1.0

        assert guard.physical_state()["rack1"]["workload"] != 999.0
        assert guard.rack_physics(1)["wetness"] == 0.0

    def test_changing_a_returned_quality_does_not_change_the_state(self):
        _, guard = make()
        quality = guard.measurement_quality(NAME)
        quality["status"] = "missing"

        assert guard.measurement_quality(NAME)["status"] == "good"


class TestConcurrentUse:

    def test_concurrent_steps_end_in_the_state_of_the_same_number_of_sequential_steps(self):
        engine, guard = make()
        _, reference = make()
        state = true_state_of(guard, engine)
        actuators = {"rack1-sprinkler": 1.0, **all_pumps(3)}
        threads, steps = 6, 12
        for _ in range(threads * steps):
            reference.evolve_step(state, actuators, {})

        def worker():
            for _ in range(steps):
                guard.evolve_step(state, actuators, {})

        with aggressive_thread_switching():
            errors = run_threads([worker] * threads, require_overlap=True)

        assert errors == []
        assert guard.physical_state() == reference.physical_state()
        # The random stream advanced exactly as often as it did sequentially.
        follow_up = guard.evolve_step(state, actuators, {})
        assert follow_up == reference.evolve_step(state, actuators, {})

    def test_a_reader_never_sees_a_half_advanced_step(self):
        engine, guard = make(racks=4)
        state = true_state_of(guard, engine)
        pumps = all_pumps(4)
        done = threading.Event()
        torn = []

        def writer():
            try:
                for _ in range(15):
                    guard.evolve_step(state, pumps, {})
            finally:
                done.set()

        def reader():
            while not done.is_set():
                inventories = {rack["agent_inventory"] for rack in guard.physical_state().values()}
                if len(inventories) != 1:
                    torn.append(inventories)

        with aggressive_thread_switching():
            errors = run_threads([writer, reader, reader], require_overlap=True)

        assert errors == []
        assert torn == []

    def test_readings_and_steps_can_interleave_without_losing_state(self):
        engine, guard = make()
        state = true_state_of(guard, engine)
        names = sorted(state)

        def stepper():
            for _ in range(20):
                guard.evolve_step(state, {}, {})

        def sampler():
            rng = random.Random(1)
            for tick, name in enumerate(names * 3, start=1):
                guard.measure_sensor(name, state[name], rng, sample_tick=tick)
                guard.measurement_quality(name)

        with aggressive_thread_switching():
            errors = run_threads([stepper, sampler, sampler], require_overlap=True)

        assert errors == []
        assert all(guard.measurement_quality(name)["status"] in {"good", "stale", "missing"} for name in names)


class TestDocumentedProperties:

    def test_the_guard_calls_only_the_engine_while_it_holds_its_lock(self, monkeypatch):
        engine, guard = make()
        state = true_state_of(guard, engine)
        held = []
        original = engine.evolve_step

        def spy(*args, **kwargs):
            held.append(guard._lock.locked())
            return original(*args, **kwargs)

        monkeypatch.setattr(engine, "evolve_step", spy)
        guard.evolve_step(state, {}, {})

        assert held == [True]

    def test_the_engine_itself_takes_no_lock(self):
        engine, _ = make()

        assert not any(isinstance(value, type(threading.Lock())) for value in vars(engine).values())

    def test_a_guard_can_share_one_engine_with_another_guard(self):
        engine, first = make()
        second = PlantStateGuard(engine, 42)
        state = true_state_of(first, engine)
        first.evolve_step(state, all_pumps(3), {})

        assert second.physical_state() == PlantStateGuard(engine, 42).physical_state()
        assert second.physical_state() != first.physical_state()
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=17aaabaa40c6d43632709aaf5396079f337e25d9db5c10eec1b35da8d4265dce2e291adc235cc6de21e3c9cb38cb433f7576698593f4780ffc998c0f101b2592 sig=NN4KLyJV3oM/8WEViFC+KDzMd4hlx/SyCxX6edsKZCbU1S+iLGg0AE0SRqdTEZ5/k3MRuMefsdh4wX+Lk4Tf7rLkQaaHeEEPxQs25jIIAKZN4t0QBkgqnU6tyvZjOplAmovr4lAfLHTe0tbZbUuUx4DayjElMghLoQ+9WMY5mmQl4CMsGDEX+zdzDa1I/SrnDlafSmqx0WMRMFtU3l8PxvruIyQNS/l0GhWL1A3++JoHEjU3xMaBauZdpgweP3ZvkzjM2pvDjEVAHqjyRAXE/kn+RADQNemWGZmJ0lfOPOSX6o14XK8sFqSBnzCPB23wAAZZoGMzEHuYE8ygHldkCYMavU7L/iP2K15g/scCr04mLM8fVy1ZV+bkzpd/p4uRkonPZPsYJX2OmHAODxY5/QAHkO57VK3dG+jLoDhY8hJfTMQnrx6sT65sEKVdd88yvGdfa/kOYptQBCnx/hbGHCJsTIyJa9nrFPGDcSoqLaB7bGTPfLS8eTcjkusaPX3BvYx0Q8aa4rBcR20FI60I0B6kW9ZMMF8s8CkbjrnNqqsy69UKwtkLLqWSNk/R7dKRpK0xd8nGGuusdPi2137++i1liBHyX+4nnDNrZMMdWO4LS6AD2iJF0wPqxcxuZKjXPnZVnQfqhvEz1Lf2cXzvWDOUHn+7JeR8wYFmDdHdSZdYeyeqinH0J//Wsi8k0xKG5kZUevE+veyd2+RyeyKzB0q7J93flcFMgEuPoAYuxw1AgMzcbTCQwA/B3h/HZaqZyue7Qh3Xtwui6SiC8GsmajGIc80OZFqw6hekf+KITcVppCpsyouYWH4va1zIwsvSixKlAuQHgsmlVmXOZs+TdBF1UZ1+ILWdZ5r13T5Yty8L9MPMLY94adJ22ndWq56eMFAsxRXOI4BqSnk78+XmZFRRIVf+xnncCuvRylL3un9MmQMTtqyBZNQ9JVQQ7KGOm2CQSLaMXSup7A+ZbG4NthJ6ywEvFhYk1BSrmXrmBbVlOOFmFdWlHU4oi7ujJW4HBXv8miIBth2UORyvhaHq8/CNT90DVrykA5Us1CAdWMeqS4VAlOfYjH0SbPhhTQU7gh8MiWxDIuTIsw5XRaMCwmmhuv3Xvmck/20smZDYA2e3EUnulQM9T1gg+r3QHHVy7JnmeUVM1ASCTDPgfuWxiB/lUrUwR2eva6/uIBASSAqB8yQz0JREYmF5B17Gbk5JyAc04KMGNHC/16R0Bc0QFElCkN6fxMjGlbaN+6NbJoeDpTIhhC0Mx29NMKLH6+S61MNwXMmpc3UQXVNhWtGF1+r2M1pzIwfXVGntFn3LsRVlIaNcxri5EFlvbCHZ6JQ7TfvP4kxvPmIslW3Z3isQKg==
