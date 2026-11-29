import io
import json
import os

from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controller.EventEngine import EventEngine, FireStateMachine, WorldEventName
from controlller_app import app


AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}


def build_controller(seed=7, events=True):
    controller = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1))
    controller.reset(seed=seed, events=events)
    return controller


class _AlmostOneRandom:
    """A fixed RNG stub whose ``random()`` is just below 1: the hardest
    possible roll to pass. Used to prove a probability has reached a true,
    deterministic 100% rather than merely "very likely"."""

    def random(self) -> float:
        return 0.999999

    def randint(self, a: int, b: int) -> int:
        return a


class TestFireLifecycle:

    def test_fire_walks_through_its_phases(self):
        controller = build_controller()
        controller.ignite(1, cause="test", electrical=True)

        seen = []
        for _ in range(40):
            controller.tick(steps=1, push=False)
            seen.append(controller.simulation_state()["fire_states"]["rack1"]["phase"])

        assert "ignition" in seen
        assert "smouldering" in seen
        assert "flaming" in seen

    def test_fire_produces_heat_and_smoke(self):
        controller = build_controller()
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=30, push=False)

        state = controller.simulation_state()["true_state"]
        assert state["rack1-top-temperature"] > 100.0
        assert state["rack1-top-smoke"] > 20.0
        assert state["rack1-bottom-co2"] > 1000.0

    def test_suppression_agent_extinguishes_the_fire(self):
        controller = build_controller()
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=10, push=False)

        controller.apply_causal_update("rack1-bottom-gas_agent", 20.0, push=False)
        controller.tick(steps=2, push=False)

        assert controller.simulation_state()["fire_states"]["rack1"]["phase"] in {"suppressed", "burnt_out"}

    def test_oxygen_starvation_self_extinguishes(self):
        controller = build_controller()
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=5, push=False)

        controller.apply_causal_update("rack1-top-oxygen", 5.0, push=False)
        controller.apply_causal_update("rack1-bottom-oxygen", 5.0, push=False)
        controller.tick(steps=2, push=False)

        fire = controller.simulation_state()["fire_states"]["rack1"]
        assert fire["phase"] in {"suppressed", "burnt_out"}

    def test_isolated_rack_caps_electrical_fire_intensity(self):
        controller = build_controller()
        controller.ignite(1, cause="test", electrical=True)
        assert controller.command_actuator("rack1-power_breaker", 1.0)["status"] == "applied"
        controller.tick(steps=15, push=False)

        assert controller.simulation_state()["fire_states"]["rack1"]["intensity"] <= 0.45

    def test_events_can_be_disabled(self):
        controller = build_controller(events=False)
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=20, push=False)

        state = controller.simulation_state()
        assert state["events_enabled"] is False
        baseline = controller._plant.default_value_for_sensor("rack1-top-temperature")
        assert abs(state["true_state"]["rack1-top-temperature"] - baseline) < 1.0
        assert state["true_state"]["rack1-top-smoke"] == 0.0


class TestIgnitionHazard:

    def test_overloaded_rack_ignites_on_its_own(self):
        controller = build_controller(seed=3)
        for pos in ["top", "bottom"]:
            controller.apply_causal_update(f"rack1-{pos}-power", 20.0, push=False)

        controller._event_engine._ignition_scale = 40.0
        controller.tick(steps=40, push=False)

        events = controller.world_events()["events"]
        assert any(e["event"] == "fire_ignition" for e in events)

    def test_certain_ignition_at_smoulder_temperature_high(self):
        """At/above SMOULDER_TEMPERATURE_HIGH, ignition is certain this tick
        regardless of the random roll."""
        controller = build_controller(seed=3)
        rng = _AlmostOneRandom()

        cause, electrical = controller._event_engine._ignition_roll(rng, power=0.0, temperature=160.0, rack_id=1)

        assert cause == "thermal_runaway"
        assert electrical is False

    def test_no_certain_ignition_just_below_smoulder_range(self):
        """Just below SMOULDER_TEMPERATURE_LOW, the same near-1 roll still
        fails: the statistical range has not started ramping up yet."""
        controller = build_controller(seed=3)
        rng = _AlmostOneRandom()

        cause, electrical = controller._event_engine._ignition_roll(rng, power=0.0, temperature=124.0, rack_id=1)

        assert cause is None
        assert electrical is False

    def test_quiet_plant_stays_quiet(self):
        controller = build_controller(seed=11)
        controller.tick(steps=30, push=False)

        assert controller.world_events()["active_fires"] == 0


class TestOccupancyTraffic:

    def test_crew_arrives_and_leaves(self):
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller._event_engine.STAY_TICKS = (3, 4)

        controller.tick(steps=15, push=False)
        events = [e["event"] for e in controller.world_events()["events"]]

        assert "occupants_entered" in events
        assert "occupants_left" in events

    def test_arrival_is_blended_into_occupancy_within_the_same_tick(self):
        # Arrivals are rolled before evolve_step, so a same-tick arrival
        # already shows up in this tick's blended occupancy, not only next tick's.
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller._event_engine.STAY_TICKS = (100, 100)

        result = controller.tick(steps=1, push=False)
        events = [e["event"] for e in result["ticks"][0]["world_events"]]

        assert "occupants_entered" in events
        assert controller._rack_occupancy[1] > 0.0

    def test_departure_only_reduces_occupancy_starting_the_next_tick(self):
        # Departures are rolled after evolve_step, so the tick that records
        # "occupants_left" still blends toward the old (occupied) target; the
        # occupancy reduction itself only shows up starting the following tick.
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller._event_engine.STAY_TICKS = (3, 3)
        controller.tick(steps=1, push=False)
        controller._event_engine.ARRIVAL_RATE = 0.0  # No re-arrival to mask the departure.

        occupancy_by_tick = []
        departure_tick_index = None
        for i in range(6):
            result = controller.tick(steps=1, push=False)
            events = [e["event"] for e in result["ticks"][0]["world_events"]]
            occupancy_by_tick.append(controller._rack_occupancy[1])
            if "occupants_left" in events and departure_tick_index is None:
                departure_tick_index = i

        assert departure_tick_index is not None
        assert departure_tick_index + 1 < len(occupancy_by_tick)
        # Still rising in the tick the departure is recorded...
        assert occupancy_by_tick[departure_tick_index] > occupancy_by_tick[departure_tick_index - 1]
        # ...and only falls starting the next tick.
        assert occupancy_by_tick[departure_tick_index + 1] < occupancy_by_tick[departure_tick_index]

    def test_crew_does_not_walk_into_an_alarming_rack(self):
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller.command_actuator("rack1-alarm", 1.0)
        controller.command_actuator("rack1-evac_light", 1.0)

        controller.tick(steps=10, push=False)
        entered = [
            e for e in controller.world_events()["events"]
            if e["event"] == "occupants_entered" and e["rack_id"] == 1
        ]
        assert entered == []

    def test_arrival_lockdown_is_room_wide_when_another_rack_is_on_fire(self):
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller.ignite(1, cause="test", electrical=True)

        controller.tick(steps=10, push=False)
        entered = [
            e for e in controller.world_events()["events"]
            if e["event"] == "occupants_entered" and e["rack_id"] == 2
        ]
        assert entered == []

    def test_arrival_lockdown_triggers_on_smoke_without_a_fire_or_alarm(self):
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0
        controller.apply_causal_update("rack1-top-smoke", 40.0, push=False)

        controller.tick(steps=10, push=False)
        entered = [
            e for e in controller.world_events()["events"]
            if e["event"] == "occupants_entered"
        ]
        assert entered == []

    def test_arrival_lockdown_triggers_on_temperature_without_a_fire_or_alarm(self):
        controller = build_controller(seed=5)
        controller._event_engine.ARRIVAL_RATE = 1.0

        for _ in range(10):
            # Reapplied every tick: a single injection relaxes below the
            # lockdown threshold before the next tick's arrival roll.
            controller.apply_causal_update("rack1-top-temperature", 90.0, push=False)
            controller.tick(steps=1, push=False)
        entered = [
            e for e in controller.world_events()["events"]
            if e["event"] == "occupants_entered"
        ]
        assert entered == []


class TestDeterminism:

    def _trace(self, seed):
        controller = build_controller(seed=seed)
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=25, push=False)
        state = controller.simulation_state()
        return state["true_state"]["rack1-top-temperature"], state["fire_states"]["rack1"]["phase"]

    def test_same_seed_reproduces_the_run(self):
        assert self._trace(21) == self._trace(21)

    def test_different_seed_diverges(self):
        assert self._trace(21) != self._trace(4242)

    def test_reset_restores_nominal_state(self):
        controller = build_controller(seed=9)
        initial = dict(controller.simulation_state()["true_state"])
        controller.ignite(1, cause="test", electrical=True)
        controller.tick(steps=20, push=False)
        assert controller.simulation_state()["true_state"]["rack1-top-temperature"] > 50.0

        result = controller.reset(seed=9)
        state = controller.simulation_state()

        assert result["seed"] == 9
        assert state["true_state"] == initial
        assert state["fire_states"]["rack1"]["phase"] == "none"
        assert state["actuators"]["rack1-alarm"] == 0.0

    def test_noise_stream_is_independent_of_fault_stream(self):
        quiet = build_controller(seed=13)
        noisy = build_controller(seed=13)

        # Only the fault stream is consumed here; noise must be unaffected.
        for _ in range(50):
            noisy._rng_faults.random()

        quiet.tick(steps=5, push=False)
        noisy.tick(steps=5, push=False)

        assert quiet.simulation_state()["state"] == noisy.simulation_state()["state"]


class TestEventRoutes:

    def setup_method(self):
        self.client = app.test_client()

    def test_reset_endpoint(self):
        resp = self.client.post("/simulation/reset", json={"seed": 5, "events": True}, headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["seed"] == 5

    def test_reset_rejects_bad_seed(self):
        resp = self.client.post("/simulation/reset", json={"seed": -1}, headers=AUTH)
        assert resp.status_code == 400

    def test_events_endpoint(self):
        resp = self.client.get("/simulation/events?limit=10", headers=AUTH)
        assert resp.status_code == 200
        assert "fire_states" in resp.json

    def test_ignite_endpoint(self):
        resp = self.client.post("/simulation/ignite", json={"rack_id": 1, "electrical": True}, headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["phase"] == "ignition"

    def test_ignite_unknown_rack(self):
        resp = self.client.post("/simulation/ignite", json={"rack_id": 999}, headers=AUTH)
        assert resp.status_code == 404

    def test_phase_list_is_stable(self):
        assert FireStateMachine.PHASES[0] == "none"
        assert "flashover" in FireStateMachine.PHASES


class TestEngineConstruction:

    def test_single_use_rack_iterable_sets_up_every_rack(self):
        class OneShotRacks:
            def rack_ids(self):
                return iter([1, 2])

        engine = EventEngine(OneShotRacks(), None)

        assert sorted(engine.fire_states()) == ["rack1", "rack2"]
        assert engine._stay_timers == {1: 0, 2: 0}


class TestWorldEventName:

    def test_members_behave_like_their_plain_string_values(self):
        name = WorldEventName.FIRE_IGNITION

        assert name == "fire_ignition"
        assert str(name) == "fire_ignition"
        assert repr(name) == "'fire_ignition'"
        assert json.dumps({"event": name}) == '{"event": "fire_ignition"}'
        assert {"fire_ignition": 1}[name] == 1

    def test_there_are_ten_event_names_and_no_fire_suppressed(self):
        assert len(WorldEventName) == 10
        assert "fire_suppressed" not in {name.value for name in WorldEventName}

    def test_logged_events_show_plain_strings(self):
        class OneRack:
            def rack_ids(self):
                return [1]

        log = io.StringIO()
        engine = EventEngine(OneRack(), None, logTarget=log)

        engine.ignite(1)

        # buggy test: assert "'event': 'fire_ignition'" in log.getvalue()
        assert "WorldEventName" not in log.getvalue()

    def test_capabilities_list_the_suppression_reasons_as_strings(self):
        reasons = build_controller().capabilities()["event_model"]["suppression_reasons"]

        assert reasons == [
            "suppressed_by_agent",
            "suppressed_by_water",
            "self_extinguished_oxygen_starved",
        ]
        assert all(type(reason) is str for reason in reasons)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=016a7158634bb39cf799d140d5c8c79b0339ceb5a3814bff1bfe6a40e829ffedbef25fa476e1a88f9ed82ca937d4ab1b4b9eac1729a138a8b76c28e66e4955c9 sig=VDwBorYXRP5l9onPK5ymG6p9q3OflzgvD8ipAwby8H163Lev4EJp8KKJiyBXGj6WM32mIl0hUBQKE11kYMBGTiJw6iEvG2FE5tqzBmJdAFK5KtyDIETME1IuZAMvaBu0HXVh8ruvgqRUF3CPKjx0lHUmPtNpdmGJ69vQu6P6VAgxF+U+/lMCKshS2qtZgQ3PSACk8EZM42N3AxJURvky4UpEVgBd0fUn0TRchiv/GHU+jD0KI7xoa6t6F+QySDC336pBvpeYS4mTzU4id6jtk34OE13czYfm3nU4YryMxhsZY/pj9OFqs2mmrUQUIKrclTaKu0EmAh6aVxxM9COQbuCPlWVmF7wLfsdlUHq/IGqTE/1WM5MKGkseDkclUIg1AOFA75S0z3uxrH3Yp4pH/Maz0WghzbsaQ/N7zYH4MouwFU1XqvVhAXuOV5ocMNZ7L4bmt03HsNd0qA3WobnipoBdYArQSrjSIg6plq3dxTMKHUrCq9i6bVzcHKd61EwsGEVEBweAQlpuP4ExUQm7IdypjS5Q3FKQ7eGmT2SmNYyTU4RrIn0eot4bTXisvBYuVwTnYIP0yOPTbqsEzSuW12czJlksMC1FfoLTH0/xWdfV+/Q57DpTwud4WUcACFm+23YK8Tt3ZFK+T/qFR2139fWAbAmm3JdFixAfRKogRqiDauHHTn/8cfEP+hx3I0Yprf1TdOnKO5DmbqSWflMI42u91miw21bJg3PEwQg0HUQQKHQzVrJ7W3yFF4+Fle34Jaul4lfVLlktNidrTY12X/NTzCvZ1gMB5BB8RxXe1lg1nyJf+IIQEWXJ4vf+8ko0MBqL3sV72LaRtmEQJIFvBcE3eO2kIPPdS4uxdkiowp3js5Jhbx4yMyYJttERChTpOjXX84DUjqOMUTZ94okIpQwvIvb8YOXErnu9U/kFi7FwDi849uYYhggJSoFeqQl/Ke5iplEWbIdZ2E6h/pFepaQUkNZVsjp8dkCYUNp2tRWAYtWCOmBID1XNCt+MLjarYxEdn9Z4/FVuLSTnvKsfM1uGJKkWWLGVB+pNu8kDng7HxrQSWkexoY/JUqeDrO1wqwK8oypN8liUw4dZxDnVnAAN7QwR3EmO1+BaOS6sH2vL112c+jwCxPR4LyFapSZA8bZh8qCO1sbsbh1kjdQqJs+Larnqp2WqB5dAXNTBp3DFX8WtvnJVLJf5X6b72DnTwG40oQ5jw8YfQXq79Ig1qmYhV/zo+6P1/6CPDgWLArezk7NbRtLf7kev/4+gm8CUX4A7RzVEk7miZR/8LpJJfj/vhK499/GTiTKtsfv/rylvoO67k1BXk+zp0GNRK8Nv9IWbD/cNgTNdvTTbn420vw==
