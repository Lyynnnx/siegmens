"""
End-to-end concurrency: real threads against the whole controller, and against a real HTTP server.

The unit tests of each component prove that it is safe on its own. These tests
run the components together, the way production does: request threads, the
autonomous clock, discovery-style registration and episode resets at the same
time. Every run is checked for overlap, so threads that merely took turns fail
the test.
"""

import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.Clock import SimulationClock
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from scripts.verify_api import ControllerServer
from threading_helpers import aggressive_thread_switching, run_threads

QUIET = logging.getLogger("test.concurrency.quiet")  # Warnings only: no per-roll [World] output.
STATUSES = {"good", "stale", "missing"}
AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}


def new_controller(tmp_path, seed=7):
    controller = SensorController(
        DataCenter(team_id=1, racks=3, servers_per_rack=1),
        audit_log_path=tmp_path / "audit.jsonl",
        logTarget=QUIET,
    )
    controller.reset(seed=seed, events=True)
    controller.ignite(2, cause="manual", electrical=True)
    controller.command_actuator("rack1-alarm", 1.0)
    controller.command_actuator("rack1-evac_light", 1.0)
    return controller


def plant_view(controller, include_version=True):
    """Everything about the plant that two equal runs must agree on."""
    state = controller.simulation_state()
    readings = controller.get_readings()
    view = {
        "state": state["state"],
        "true_state": state["true_state"],
        "physical_state": state["physical_state"],
        "fire_states": state["fire_states"],
        "occupancy": state["occupancy"],
        "actuator_effective": state["actuator_effective"],
        "readings": readings["readings"],
        "quality": readings["quality"],
    }
    if include_version:
        view["version"] = state["version"]
        view["merkle_root"] = state["merkle_root"]
    return view


def poll_until(done, controller, problems):
    """Read through every public read path until ``done`` is set, checking each answer on its way."""
    last_version = -1
    seen_roots = {}
    sensor = "rack1-top-temperature"
    while not done.is_set():
        readings = controller.get_readings()
        if set(readings["quality"]) != set(readings["readings"]):
            problems.append("quality keys differ from reading keys")
        if any(entry["status"] not in STATUSES or entry["age_seconds"] < 0 for entry in readings["quality"].values()):
            problems.append("invalid quality entry")
        if readings["version"] < last_version:
            problems.append(f"version went back from {last_version} to {readings['version']}")
        last_version = readings["version"]
        # One version is one state: the root and the values at that version must never differ.
        fingerprint = (readings["merkle_root"], tuple(sorted(readings["readings"].items())))
        if seen_roots.setdefault(readings["version"], fingerprint) != fingerprint:
            problems.append(f"two different states at version {readings['version']}")

        samples = controller.get_history(sensor, limit=20)["samples"]
        versions = [sample["version"] for sample in samples]
        if versions != sorted(set(versions)):
            problems.append("history versions are not strictly increasing")
        if any(sample["quality"]["status"] not in STATUSES for sample in samples):
            problems.append("history sample without quality")

        listing = controller.list_sensors(rack_id=1)
        if any(entry["quality"]["status"] not in STATUSES for entry in listing["sensors"]):
            problems.append("listing entry without quality")
        physics = controller.simulation_state()["physical_state"]
        if set(physics) != {"rack1", "rack2", "rack3"}:
            problems.append(f"physical state has racks {sorted(physics)}")
        if "measurement_model" not in controller.capabilities()["sensor_types"]["temperature"]:
            problems.append("capabilities lost the measurement model")


class TestControllerUnderConcurrentLoad:

    def test_concurrent_ticks_and_polling_end_in_the_state_of_the_same_sequential_ticks(self, tmp_path):
        total, tickers, readers = 60, 4, 3
        (tmp_path / "ref").mkdir()
        reference = new_controller(tmp_path / "ref")
        controller = new_controller(tmp_path)
        for _ in range(total):
            reference.tick(steps=1)
        done = threading.Event()
        problems = []
        finished = []

        def ticker():
            for _ in range(total // tickers):
                controller.tick(steps=1)
            finished.append(1)
            if len(finished) == tickers:
                done.set()

        def reader():
            poll_until(done, controller, problems)

        with aggressive_thread_switching():
            errors = run_threads([ticker] * tickers + [reader] * readers, require_overlap=True)

        assert errors == []
        assert problems == []
        assert plant_view(controller) == plant_view(reference)
        # The fire really burned, so the physics and the guard were exercised together.
        assert controller.simulation_state()["fire_states"]["rack2"]["fuel_remaining"] < 100.0

    def test_the_clock_requests_commands_and_resets_can_all_run_at_once(self, tmp_path):
        controller = new_controller(tmp_path)
        clock = SimulationClock(controller, hz=250, logTarget=QUIET)
        started = time.monotonic()
        done = threading.Event()
        problems = []
        counts = {"commands": 0, "ticks": 0, "resets": 0}

        def commander():
            value = 0.0
            while not done.is_set():
                value = 1.0 - value
                for name in ("rack1-alarm", "rack1-evac_light", "rack3-hvac"):
                    controller.command_actuator(name, value)
                counts["commands"] += 1

        def ticker():
            while not done.is_set():
                controller.tick(steps=2)
                counts["ticks"] += 2

        def resetter():
            seed = 100
            while not done.is_set():
                seed += 1
                controller.reset(seed=seed, events=True)
                counts["resets"] += 1
                time.sleep(0.05)

        def reader():
            poll_until(done, controller, problems)

        def supervisor():
            # Run for at least 1.5 s and until every thread made progress; a slow CI host only runs longer.
            while True:
                elapsed = time.monotonic() - started
                progressed = (
                    clock.status()["ticks"] > 20
                    and counts["commands"] > 5
                    and counts["ticks"] > 20
                    and counts["resets"] > 3
                )
                if (elapsed >= 1.5 and progressed) or elapsed >= 60:
                    break
                time.sleep(0.01)
            done.set()

        clock.start()
        try:
            with aggressive_thread_switching():
                errors = run_threads(
                    [commander, ticker, resetter, supervisor] + [reader] * 3, require_overlap=True
                )
        finally:
            status = clock.stop()

        assert errors == []
        assert problems == []
        assert status["errors"] == 0
        assert status["ticks"] > 20, "the clock did not run alongside the other threads"
        assert counts["commands"] > 5 and counts["ticks"] > 20 and counts["resets"] > 3
        # After a reset storm the plant must still be exactly a freshly seeded plant.
        controller.reset(seed=7, events=True)
        assert plant_view(controller, include_version=False) == plant_view(
            new_controller_without_ignition(tmp_path), include_version=False
        )


def new_controller_without_ignition(tmp_path):
    other = tmp_path / "fresh"
    other.mkdir(exist_ok=True)
    controller = SensorController(
        DataCenter(team_id=1, racks=3, servers_per_rack=1), audit_log_path=other / "audit.jsonl", logTarget=QUIET,
    )
    controller.reset(seed=7, events=True)
    return controller


@pytest.fixture(scope="module")
def server():
    audit = os.path.join(tempfile.mkdtemp(prefix="concurrency-audit-"), "audit.jsonl")
    # Rate limiting is per token and route; a load test would only measure it.
    controller = ControllerServer(audit, extra_env={"CONTROLLER_RATE_LIMIT_PER_MIN": "0"}).start()
    try:
        yield controller
    finally:
        controller.stop()


class TestRealHttpServerUnderConcurrentClients:

    def test_many_clients_hammer_every_route_family_without_a_bad_answer(self, server):
        clients, rounds = 8, 20
        failures = []
        versions = []
        lock = threading.Lock()

        def client(index):
            def run():
                session = requests.Session()
                session.headers.update(AUTH)
                last = -1
                for round_number in range(rounds):
                    value = (round_number + index) % 2
                    calls = [
                        ("GET", "/sensors/readings", None),
                        ("POST", "/simulation/tick", {"steps": 1}),
                        ("GET", "/sensors/rack1-top-temperature/history?limit=5", None),
                        ("GET", "/simulation/state", None),
                        ("POST", "/actuator/rack1-alarm/command", {"value": value}),
                        ("GET", "/capabilities", None),
                    ]
                    for method, path, body in calls:
                        response = session.request(method, f"{server.base_url}{path}", json=body, timeout=30)
                        if response.status_code != 200:
                            failures.append((method, path, response.status_code, response.text[:120]))
                            continue
                        payload = response.json()
                        if path == "/sensors/readings":
                            if set(payload["quality"]) != set(payload["readings"]):
                                failures.append(("quality keys differ", path))
                            if payload["version"] < last:
                                failures.append(("version went back", last, payload["version"]))
                            last = payload["version"]
                            with lock:
                                versions.append((payload["version"], payload["merkle_root"]))
                        elif "history" in path:
                            if any(s["quality"]["status"] not in STATUSES for s in payload["samples"]):
                                failures.append(("history without quality", path))
                        elif path == "/simulation/state" and "physical_state" not in payload:
                            failures.append(("no physical_state", path))
            return run

        errors = run_threads([client(index) for index in range(clients)], require_overlap=True)

        assert errors == []
        assert failures == []
        roots = {}
        for version, root in versions:
            assert roots.setdefault(version, root) == root, f"two different roots at version {version}"
        assert len(versions) == clients * rounds
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=80209b8a720025ef556049e106ce5a9bbeab914195ef21c334139425e84ab19bde74fd9dd119ec16c395901f297143bb53210eb89229a077d9795f8ef964a101 sig=op9YxGdxxXnNUBlBK84QgWSjd1pcGLov9kF0kXiLflwU1sBQrDhrRd66QAMRS5YPWeZ1sxsL/XODj56Y1xkfZliBztOGSSfuSqLDDv4P2z3dvpcWJFTLuW12OrCTgNpYtx3u8Bfb1zRYMzwLw8mHN6NUeHP00WNKb4/ypOe3mFo4NiUz4ESsxlXA9ASyXXcETT1WMex8TzoeMgq1XEKaozRy3LRl3SyWmNEdy8vpZwoUA8dlU+/DDhy7txJ8VTpgrkComwIXq2KnnQBBMP9E1EicuH+fbp6Ydzs7X6GNh82eVUj8zwhWIUWeEGELd9ZEQLhpXmJouag6JKRiG+IvskUdQCOecK5hAXdQbJIUq+p+fbg5IanVIfQbsw9n4FoW4R06+bbkFaKHzeTxM4otPcbmwn/J1gRCZZ6yvNschmyf0nPcVYqLLfw3SOjvB6MMfSrG0xFHIuNhY7ayEuqHh6u1PjPjDRMUv/gA70Q+9BY85hh6hD00Eur19O+d0XKI3VpSdkyNzuTpGK1TxXp2sBFFdASTuVUXn948VAs521GKlDApYfK0Jerdm+cLRCHys0zTDiVl4luq03t6yaD8RBW3/rhiJesA2//kJfsrY3fZksIYRK0ZdvAGeGES+aCIVLoP7d76Hz9JPOpwCLfF+gBbJTTK3uCyppdWx3/40JZogahVh+8ljXJyIPmdu0vOgY3U2QD0RQB34C0U8nxdRSRcKv4i9NxsZqW8I2V+SLg+C4G2dr6uQLhz1kNnS3v9q1+RUvaDdIYXFfQYYx93fZWCYOw/eTT5UzfnDzSwAlVxFmKxsHVLnA3QVzoYRd7kY6Xqc3PL7vb7HfzhKK5VO9IabD6sHEBYc+uS5CgLkU/ylGgsBc2IbpUN0cL/EUE+lekRvqQA6imVEvQBzNn9Uzpu2BMZ0LkiuZPww8m3jNMPnm3UjUfNwrOvcKZ+EOwq8eF9o/bvLTMJGXXIQGu1efPzwmf8kzz/8B1D4wX6EHyPxhRQnx2NTeznCM+YfVnUlV6H5o1e1EK3Orh56qblUioHuqOsrjoeNBTLoRCnEUSWU26B5+EA4ffmEnra8A/vVULp8MYFHwYgVQQt6on5IGqSwy0y9o6eLigpFJePKV/3mq9bgozLbI68DfQtTuedM1qYUDCF358bQQ6FfOMf/1xEfst7iP+DB7FX9dOBwhvkG6I3eK58cyxbRSV0ubCHtGi9CvYZOBeqd8PPOZLp5fpkbifo/ufN4TyX2vhEUmlt7W0osGpi31QiS59VekE0rW+y8ws8yPBAax72zAEWBwLIvMHpH+pJvpJTkfQT1DT5frbQnlpUxbKOx4X61cHSF42VfEIh2lsglWqvZUpHog==
