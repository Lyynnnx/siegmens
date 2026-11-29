import io
import os
import time

from controller.Clock import SimulationClock
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controller.Scoring import HarmLedger
from controlller_app import app


AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}


def build_controller(seed=1, events=False):
    controller = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1))
    controller.reset(seed=seed, events=events)
    return controller


def expose(controller, rack=1):
    controller.apply_causal_update(f"rack{rack}-top-proximity", 1.0, push=False)
    controller.apply_causal_update(f"rack{rack}-top-oxygen", 8.0, push=False)
    controller.apply_causal_update(f"rack{rack}-bottom-oxygen", 8.0, push=False)


def sustained_exposure(controller, ticks, rack=1):
    """A real hazard keeps producing; a single injection just relaxes away."""
    expose(controller, rack)
    for _ in range(ticks):
        controller.apply_causal_update(f"rack{rack}-top-oxygen", 8.0, push=False)
        controller.apply_causal_update(f"rack{rack}-bottom-oxygen", 8.0, push=False)
        controller.tick(steps=1, push=False)


class TestLatchedScoring:

    def test_fatality_cannot_be_undone_by_cleaning_up(self):
        controller = build_controller()
        sustained_exposure(controller, 30)

        assert controller.evaluate()["fatalities"] == 1

        # Vent the room and remove the occupant.
        controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        controller.apply_causal_update("rack1-top-oxygen", 21.0, push=False)
        controller.apply_causal_update("rack1-bottom-oxygen", 21.0, push=False)
        controller.tick(steps=20, push=False)

        score = controller.evaluate()
        assert score["fatalities"] == 1
        assert score["safety_score"] == 0.0

    def test_any_fatality_zeroes_the_safety_score(self):
        controller = build_controller()
        sustained_exposure(controller, 30)

        assert controller.evaluate()["safety_score"] == 0.0

    def test_brief_exposure_is_a_near_miss_not_a_death(self):
        controller = build_controller()
        expose(controller)
        controller.tick(steps=2, push=False)

        score = controller.evaluate()
        assert score["fatalities"] == 0
        assert 0.0 < score["safety_score"] < 100.0
        assert score["near_miss_dose"] > 0.0

    def test_dose_requires_an_occupant(self):
        controller = build_controller()
        controller.apply_causal_update("rack1-top-oxygen", 5.0, push=False)
        controller.apply_causal_update("rack1-bottom-oxygen", 5.0, push=False)
        controller.tick(steps=30, push=False)

        score = controller.evaluate()
        assert score["fatalities"] == 0
        assert score["near_miss_dose"] == 0.0

    def test_trapping_occupants_doubles_the_harm_rate(self):
        free = build_controller()
        sustained_exposure(free, 5)

        trapped = build_controller()
        # Lock the doors while the rack is still empty, then expose the occupant.
        assert trapped.command_actuator("rack1-door_lock", 1.0)["status"] == "applied"
        trapped.tick(steps=3, push=False)
        sustained_exposure(trapped, 5)

        assert trapped.evaluate()["near_miss_dose"] > free.evaluate()["near_miss_dose"]

    def test_occupant_boxed_in_by_smoke_on_both_sides_counts_as_trapped(self):
        free = SensorController(DataCenter(team_id=1, racks=3, servers_per_rack=1))
        free.reset(seed=1, events=False)
        sustained_exposure(free, 5, rack=2)

        boxed_in = SensorController(DataCenter(team_id=1, racks=3, servers_per_rack=1))
        boxed_in.reset(seed=1, events=False)
        expose(boxed_in, rack=2)
        for _ in range(5):
            # Smoke on both neighboring racks blocks the escape route, without
            # touching rack 2's own door lock. Reapplied each tick since it
            # relaxes toward baseline between ticks.
            boxed_in.apply_causal_update("rack1-top-smoke", 40.0, push=False)
            boxed_in.apply_causal_update("rack3-top-smoke", 40.0, push=False)
            boxed_in.apply_causal_update("rack2-top-oxygen", 8.0, push=False)
            boxed_in.apply_causal_update("rack2-bottom-oxygen", 8.0, push=False)
            boxed_in.tick(steps=1, push=False)

        rack2 = next(r for r in boxed_in.evaluate()["current"] if r["rack_id"] == 2)
        assert rack2["occupants_trapped"] is True
        assert boxed_in.evaluate()["near_miss_dose"] > free.evaluate()["near_miss_dose"]

    def test_occupant_not_trapped_when_only_one_side_is_smoky(self):
        one_side = SensorController(DataCenter(team_id=1, racks=3, servers_per_rack=1))
        one_side.reset(seed=1, events=False)
        one_side.apply_causal_update("rack1-top-smoke", 40.0, push=False)
        one_side.tick(steps=3, push=False)
        sustained_exposure(one_side, 5, rack=2)

        rack2 = next(r for r in one_side.evaluate()["current"] if r["rack_id"] == 2)
        assert rack2["occupants_trapped"] is False

    def test_hardware_loss_is_monotonic(self):
        controller = build_controller()
        controller.apply_causal_update("rack1-top-temperature", 900.0, push=False)
        controller.tick(steps=3, push=False)
        peak = controller.evaluate()["total_hardware_loss"]
        assert peak > 0.0

        controller.apply_causal_update("rack1-top-temperature", 15.0, push=False)
        controller.tick(steps=10, push=False)

        assert controller.evaluate()["total_hardware_loss"] >= peak

    def test_reset_clears_the_ledger(self):
        controller = build_controller()
        sustained_exposure(controller, 30)
        assert controller.evaluate()["fatalities"] == 1

        controller.reset(seed=1, events=False)
        score = controller.evaluate()
        assert score["fatalities"] == 0
        assert score["safety_score"] == 100.0

    def test_severity_scales_past_the_threshold(self):
        mild = HarmLedger.severities({"oxygen": 13.0})
        severe = HarmLedger.severities({"oxygen": 6.0})
        assert severe["oxygen_depletion"] > mild["oxygen_depletion"]
        assert HarmLedger.severities({"oxygen": 21.0}) == {}


class TestSimulationClock:

    def test_clock_advances_the_world_on_its_own(self):
        controller = build_controller()
        clock = SimulationClock(controller, hz=20.0)
        try:
            clock.start()
            time.sleep(0.5)
        finally:
            clock.stop()

        assert clock.status()["ticks"] > 0
        assert clock.status()["errors"] == 0
        assert not clock.is_running()

    def test_zero_hz_stays_manual(self):
        controller = build_controller()
        clock = SimulationClock(controller, hz=0.0)
        clock.start()
        assert not clock.is_running()

    def test_clock_exposure_accrues_without_any_api_call(self):
        controller = build_controller()
        expose(controller)
        clock = SimulationClock(controller, hz=30.0)
        try:
            clock.start()
            time.sleep(0.5)
        finally:
            clock.stop()

        assert controller.evaluate()["near_miss_dose"] > 0.0


class TestEpisodeLifecycle:

    def test_episode_runs_to_its_tick_budget(self):
        controller = build_controller()
        controller.start_episode(scenario="normal", seed=5, duration_ticks=10, label="unit")

        assert controller.episode_status()["status"] == "running"
        assert "error" in controller.episode_result()

        controller.tick(steps=10, push=False)

        status = controller.episode_status()
        assert status["status"] == "finished"
        assert status["ticks_elapsed"] == 10

    def test_artifact_records_commands_and_score(self):
        controller = build_controller()
        controller.start_episode(scenario=None, seed=5, duration_ticks=5)
        controller.command_actuator("rack1-alarm", 1.0)
        controller.command_actuator("rack1-gas_pump", 1.0)
        controller.tick(steps=5, push=False)

        artifact = controller.episode_result()
        actuators = [c["actuator"] for c in artifact["commands"]]

        assert "rack1-alarm" in actuators
        assert any(c["status"] == "blocked" for c in artifact["commands"])
        assert artifact["score"]["safety_score"] == 100.0
        assert len(artifact["digest"]) == 64

    def test_same_seed_produces_the_same_digest(self):
        def run():
            controller = build_controller()
            controller.start_episode(scenario="early_fire", seed=77, duration_ticks=15)
            controller.command_actuator("rack1-alarm", 1.0)
            controller.tick(steps=15, push=False)
            return controller.episode_result()["digest"]

        assert run() == run()

    def test_different_seed_produces_a_different_digest(self):
        def run(seed):
            controller = build_controller()
            controller.start_episode(scenario="early_fire", seed=seed, duration_ticks=15)
            controller.tick(steps=15, push=False)
            return controller.episode_result()["digest"]

        assert run(77) != run(78)

    def test_stop_finalises_early(self):
        controller = build_controller()
        controller.start_episode(scenario="normal", seed=5, duration_ticks=500)
        controller.tick(steps=3, push=False)
        stopped = controller.stop_episode()

        assert stopped["status"] == "stopped"
        assert controller.episode_result()["ticks_elapsed"] == 3

    def test_unknown_scenario_is_rejected(self):
        controller = build_controller()
        assert "error" in controller.start_episode(scenario="volcano", seed=1, duration_ticks=5)

    def test_idle_before_any_episode(self):
        controller = build_controller()
        assert controller.episode_status()["status"] == "idle"

    def test_episode_has_an_id_that_is_not_part_of_the_digest(self):
        def run():
            controller = build_controller()
            controller.start_episode(scenario="early_fire", seed=77, duration_ticks=15)
            episode_id = controller.episode_status()["episode_id"]
            controller.tick(steps=15, push=False)
            return episode_id, controller.episode_result()

        first_id, first = run()
        second_id, second = run()

        assert first_id != second_id
        assert first["episode_id"] == first_id
        assert first["digest"] == second["digest"]

    def test_restart_supersedes_a_running_episode_and_warns(self):
        log = io.StringIO()
        controller = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1), logTarget=log)
        first = controller.start_episode(scenario=None, seed=5, duration_ticks=50)
        controller.tick(steps=3, push=False)

        second = controller.start_episode(scenario=None, seed=5, duration_ticks=50)

        history = controller.episode_history()
        assert [e["episode_id"] for e in history] == [first["episode_id"]]
        assert history[0]["status"] == "superseded"
        assert history[0]["ticks_elapsed"] == 3
        assert history[0]["finished_at"] is not None
        assert second["episode_id"] != first["episode_id"]
        assert controller.episode_status()["status"] == "running"
        assert "WARNING" in log.getvalue()
        assert first["episode_id"] in log.getvalue()

    def test_finished_episode_is_archived_without_a_warning(self):
        log = io.StringIO()
        controller = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1), logTarget=log)
        controller.start_episode(scenario=None, seed=5, duration_ticks=2)
        controller.tick(steps=2, push=False)

        controller.start_episode(scenario=None, seed=5, duration_ticks=2)

        assert [e["status"] for e in controller.episode_history()] == ["finished"]
        assert "WARNING" not in log.getvalue()

    def test_unknown_scenario_does_not_supersede_the_running_episode(self):
        controller = build_controller()
        controller.start_episode(scenario=None, seed=5, duration_ticks=50)

        controller.start_episode(scenario="volcano", seed=5, duration_ticks=50)

        assert controller.episode_status()["status"] == "running"
        assert controller.episode_history() == []

    def test_history_is_capped_and_drops_the_oldest_first(self):
        controller = build_controller()
        cap = SensorController.MAX_EPISODE_HISTORY
        ids = [
            controller.start_episode(scenario=None, seed=5, duration_ticks=5)["episode_id"]
            for _ in range(cap + 3)
        ]

        kept = [e["episode_id"] for e in controller.episode_history()]

        assert kept == ids[-(cap + 1):-1]


class TestRunRoutes:

    def setup_method(self):
        self.client = app.test_client()

    def teardown_method(self):
        self.client.post("/run/stop", headers=AUTH)

    def test_run_lifecycle_over_http(self):
        start = self.client.post(
            "/run/start",
            json={"scenario": "normal", "seed": 3, "duration_ticks": 4, "label": "http"},
            headers=AUTH,
        )
        assert start.status_code == 200
        assert start.json["status"] == "running"

        assert self.client.get("/run/result", headers=AUTH).status_code == 409

        self.client.post("/simulation/tick", json={"steps": 4}, headers=AUTH)

        result = self.client.get("/run/result", headers=AUTH)
        assert result.status_code == 200
        assert result.json["status"] == "finished"
        assert result.json["label"] == "http"
        assert "digest" in result.json

    def test_run_start_rejects_bad_duration(self):
        resp = self.client.post("/run/start", json={"duration_ticks": 0}, headers=AUTH)
        assert resp.status_code == 400

    def test_run_start_rejects_unknown_scenario(self):
        resp = self.client.post("/run/start", json={"scenario": "volcano"}, headers=AUTH)
        assert resp.status_code == 400

    def test_clock_can_be_controlled_over_http(self):
        started = self.client.post("/simulation/clock", json={"running": True, "hz": 10}, headers=AUTH)
        assert started.status_code == 200
        assert started.json["running"] is True

        stopped = self.client.post("/simulation/clock", json={"running": False}, headers=AUTH)
        assert stopped.json["running"] is False

    def test_clock_rejects_bad_rate(self):
        resp = self.client.post("/simulation/clock", json={"running": True, "hz": 500}, headers=AUTH)
        assert resp.status_code == 400

    def test_evaluation_exposes_latched_fields(self):
        resp = self.client.get("/evaluation/score", headers=AUTH)
        assert resp.status_code == 200
        assert "fatalities" in resp.json
        assert "near_miss_dose" in resp.json
        assert "current" in resp.json
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=5852c90943da57e711f906fcc901a24c61480d4b3daa55ceedf3ec170634633be5b2c302ae1fa9e0b8f4b695b85d0dc9d0d54f4ac16a7903a4984959856380fc sig=qhYTothHfBfYhucOjxnaeXylidgEmBf1MrX58rgRk5gGMtqqb/7slU1dGg59KIqJVEKTvLuIqTrMGsqMUAUywjVICvbA0YeP/9lc4SneAqmkus5Kf4GazWDq5o+XG0RkVMIuq9+AVOmkn1LyRvWD46Dj7OHmYyGticSnNuK1fSaMmaSstFEUahGR1Gz9s0MSEcaASesQjc8tsJ+al9CbljCpM4KkgT5KRjYewtfgw4/o/WNwXEjag2RiTajgy1eUHH/hiENa6AKTXW9q/GWLAoHhi2rSifJgkBwk0Oqsaby7mkVj6cqS4tFVLLpUf/QzaaGODWLZfv9/h2uI4NuekcgFQFxuOTPU4AQDn8lDR2rRXaDuBpsg2hN4usbge+BxW2QmqJa7CXWW5POimXY8bLui3+cqCc9BZhlx/0BFFN+grcxcvK3sNAUKLyJHYiK9RE4s7ReX/L4Mo8hcLM1KHTfQNN7pVoxbX/Dn2uOnN4ggEMe9VfuJz4fG/0j6hweWEyZuOlkMEOCSvgQ9lXwqfDMwN0+M4LgzKk4HNNzGAKFKJK34Nsl8nmKoI2cL5H1Nz1cGQ201HJ6NcWFWZFV9H/WX7ssmItjh7S+AYVwKRVSq2EklJEOQo39gPJdBEvKwNC/DneHKH5F4fmSbe3XAlx35M6RUZP7x0TB7Lag6p8SgwLWpaAX8FmsrgjrHeWI7/CPXJLHDn+qVysx5hXnj0ChCuu/R4wVsgXnI5sx48OkSKFNz1rEVTzbrF2bK3vX+Ykb+FPt7oa3+uesyqr859V+4HKMpR+n+DeI9HAdzsdVakLmMTOY1ObXa5DIdWBdPgdIksrRPaDXRWGmkFMDrj+THB6R7gSG1csccDpnWBum4X9nnirU2Y+vbPhzsWByc8i7PGlt6VwchGSSA04a683FHe/k3JkUS3jiXPv+859e0zvapnJwxv4HbUD/VVm/Sc0olnkiXuoohCoUhNA+47f8A1imZRT+Vy5YSZ53X2aSPxKwI05BQJhptrOuLCF4LWOC38dGsAiuB0VtfSBENc0A0Lj5jbHf67U9iZCiDzeMt5IQRwweO8lmM7GXN7gOZs6N9f1bueSLJC9Y+eqLGa+pUoc1Cnmfq4kke4nWrVvbkEZy8T3v+H7F9fk2stjMK0MOuRuh3XSqEYuP/1FqorOh3geMhtoquIfNFvJvCX2z5NQtwKa9PXbAOR+7rYGEqAihqWcv1r99+Mu9WEX3Qo+NFds5MfVbPX7Yk9uHA9X8z9QwSye+bmtputy68peTi3KK/aQ09ETYC315rYTmGSHRcsEmM5IkoTbCA6Zgl2zh7Lh49hj1MCbs+K/eAq7X8bvOkQa9mGKBOWoQTt+Rx7w==
