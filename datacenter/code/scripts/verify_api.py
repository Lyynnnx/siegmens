#!/usr/bin/env python3
"""
Checkpoint 3.1 verification harness for the API and its base guardrails.

Unlike scripts/verify_engine.py, this talks to a real HTTP server over a real
socket. By default it boots the controller itself on a free port with an
isolated audit log; point it at a deployment instead with BASE_URL.

Usage:
    python scripts/verify_api.py
    python scripts/verify_api.py --verbose
    BASE_URL=http://127.0.0.1:6000 TOKEN=<your AUTH_TOKEN> python scripts/verify_api.py

The throwaway local server gets a random token for this run. A deployment needs
your own token in TOKEN (or CONTROLLER_AUTH_TOKEN); there is no default.
"""

import argparse
import contextlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import requests

CODE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CODE_DIR)

RACK = 2
TOKEN = (
    os.getenv("TOKEN")
    or os.getenv("CONTROLLER_AUTH_TOKEN")
    or ("" if os.getenv("BASE_URL") else secrets.token_urlsafe(24))
)
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TIMEOUT = 10


class CheckResult:
    def __init__(self, group, name, status, detail=""):
        self.group = group
        self.name = name
        self.status = status  # "pass" | "fail" | "skip"
        self.detail = detail


def free_port():
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ControllerServer:
    """Runs controlller_app in a subprocess on a real port."""

    def __init__(self, audit_path, port=None, extra_env=None):
        self.audit_path = audit_path
        self.port = port or free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.extra_env = extra_env or {}
        self._proc = None

    def start(self, wait=30.0):
        env = dict(os.environ)
        env.update({
            "CONTROLLER_AUTH_TOKEN": TOKEN,
            "GUARDRAIL_AUDIT_LOG": self.audit_path,
            "SIMULATION_TICK_HZ": "0",          # manual ticking keeps checks deterministic
            "SIMULATION_EVENTS_ENABLED": "0",
            "PYTHONUNBUFFERED": "1",
        })
        env.update(self.extra_env)
        self._proc = subprocess.Popen(
            [sys.executable, "-c",
             f"import controlller_app; controlller_app.app.run("
             f"host='127.0.0.1', port={self.port}, threaded=True)"],
            cwd=CODE_DIR, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        deadline = time.time() + wait
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError("controller process exited during startup")
            try:
                if requests.get(f"{self.base_url}/health", timeout=2).status_code == 200:
                    return self
            except requests.RequestException:
                time.sleep(0.25)
        raise RuntimeError(f"controller did not become reachable within {wait}s")

    def stop(self):
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None


class Api:
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")

    def get(self, path, **kwargs):
        return requests.get(f"{self.base_url}{path}", headers=AUTH, timeout=TIMEOUT, **kwargs)

    def post(self, path, payload=None, **kwargs):
        return requests.post(f"{self.base_url}{path}", json=payload,
                             headers=AUTH, timeout=TIMEOUT, **kwargs)

    def reading(self, sensor):
        return self.get("/sensors/readings").json()["readings"][sensor]

    def rack_mean(self, measurand, rack=RACK):
        readings = self.get("/sensors/readings").json()["readings"]
        values = [readings[f"rack{rack}-{pos}-{measurand}"] for pos in ("top", "bottom")]
        return sum(values) / len(values)

    def reset(self, seed=17):
        return self.post("/simulation/reset", {"seed": seed, "events": False})


# ---------------------------------------------------------------------------
# Reachability and authentication
# ---------------------------------------------------------------------------

def check_reachability(api):
    results = []

    response = requests.get(f"{api.base_url}/health", timeout=TIMEOUT)
    results.append(CheckResult(
        "reachability", "server answers /health without auth",
        "pass" if response.status_code == 200 else "fail",
        f"(HTTP {response.status_code})",
    ))

    body = response.json()
    results.append(CheckResult(
        "reachability", "health reports the device population",
        "pass" if body.get("sensor_count", 0) > 0 and body.get("actuator_count", 0) > 0 else "fail",
        f"({body.get('sensor_count')} sensors, {body.get('actuator_count')} actuators)",
    ))

    anonymous = requests.get(f"{api.base_url}/simulation/state", timeout=TIMEOUT)
    results.append(CheckResult(
        "reachability", "protected route rejects anonymous access",
        "pass" if anonymous.status_code == 401 else "fail",
        f"(HTTP {anonymous.status_code})",
    ))

    bad_token = requests.get(f"{api.base_url}/simulation/state",
                             headers={"Authorization": "Bearer wrong"}, timeout=TIMEOUT)
    results.append(CheckResult(
        "reachability", "protected route rejects an invalid token",
        "pass" if bad_token.status_code == 401 else "fail",
        f"(HTTP {bad_token.status_code})",
    ))

    authorized = api.get("/simulation/state")
    results.append(CheckResult(
        "reachability", "protected route accepts a valid token",
        "pass" if authorized.status_code == 200 else "fail",
        f"(HTTP {authorized.status_code})",
    ))
    return results


# ---------------------------------------------------------------------------
# Sensor data retrieval
# ---------------------------------------------------------------------------

def check_sensor_retrieval(api):
    results = []
    api.reset()

    inventory = api.get("/sensors").json()
    results.append(CheckResult(
        "sensor_read", "GET /sensors returns the inventory",
        "pass" if inventory["count"] == 200 else "fail",
        f"({inventory['count']} sensors)",
    ))

    first = inventory["sensors"][0]
    has_metadata = all(k in first for k in ("name", "sensor_type", "unit", "range", "rack_id", "position"))
    results.append(CheckResult(
        "sensor_read", "inventory entries carry unit and range metadata",
        "pass" if has_metadata else "fail",
    ))

    readings = api.get("/sensors/readings").json()
    results.append(CheckResult(
        "sensor_read", "GET /sensors/readings returns every value",
        "pass" if readings["count"] == 200 and all(v is not None for v in readings["readings"].values()) else "fail",
        f"({readings['count']} readings)",
    ))

    filtered = api.get("/sensors/readings?rack_id=1&sensor_type=oxygen").json()
    results.append(CheckResult(
        "sensor_read", "readings can be filtered by rack and type",
        "pass" if filtered["count"] == 2 else "fail",
        f"({filtered['count']} readings)",
    ))

    api.post("/simulation/tick", {"steps": 6, "push": False})
    history = api.get(f"/sensors/rack{RACK}-top-temperature/history?limit=20").json()
    monotonic_versions = [s["version"] for s in history["samples"]]
    results.append(CheckResult(
        "sensor_read", "GET /sensors/{name}/history returns a growing time series",
        "pass" if history["count"] >= 6 and monotonic_versions == sorted(monotonic_versions) else "fail",
        f"({history['count']} samples)",
    ))

    results.append(CheckResult(
        "sensor_read", "history rejects an unknown sensor name",
        "pass" if api.get("/sensors/not-a-sensor/history").status_code == 400 else "fail",
    ))

    capabilities = api.get("/capabilities").json()
    results.append(CheckResult(
        "sensor_read", "GET /capabilities describes sensors and actuators",
        "pass" if len(capabilities["sensor_types"]) == 10 and len(capabilities["actuator_types"]) == 8 else "fail",
        f"({len(capabilities['sensor_types'])} sensor types, {len(capabilities['actuator_types'])} actuator types)",
    ))

    # Values must actually move when the world advances.
    before = api.rack_mean("temperature")
    api.post("/simulate/update", {"sensor_name": f"rack{RACK}-top-temperature", "value": 200.0, "push": False})
    after = api.rack_mean("temperature")
    results.append(CheckResult(
        "sensor_read", "readings reflect simulation changes",
        "pass" if after > before else "fail",
        f"({before:.1f} -> {after:.1f} C)",
    ))
    return results


# ---------------------------------------------------------------------------
# Test 1: a valid command must change the world
# ---------------------------------------------------------------------------

def check_test1_valid_command(api):
    results = []

    # 1a: cooling must lower the measured temperature.
    api.reset()
    baseline = api.rack_mean("temperature")

    command = api.post(f"/actuator/rack{RACK}-hvac/command", {"value": 1})
    results.append(CheckResult(
        "test1_command", "valid command is accepted (HTTP 200, applied)",
        "pass" if command.status_code == 200 and command.json()["status"] == "applied" else "fail",
        f"(HTTP {command.status_code}, {command.json().get('status')})",
    ))

    state = api.get(f"/actuator/rack{RACK}-hvac").json()
    results.append(CheckResult(
        "test1_command", "actuator reports the commanded state",
        "pass" if state["value"] == 1.0 else "fail",
    ))

    api.post("/simulation/tick", {"steps": 12, "push": False})

    effective = api.get(f"/actuator/rack{RACK}-hvac").json()["effective_value"]
    results.append(CheckResult(
        "test1_command", "actuator becomes effective in the simulation",
        "pass" if effective > 0.0 else "fail",
        f"(effective={effective:.2f})",
    ))

    cooled = api.rack_mean("temperature")
    results.append(CheckResult(
        "test1_command", "sensor data changes accordingly (hvac -> temperature down)",
        "pass" if cooled < baseline else "fail",
        f"({baseline:.1f} -> {cooled:.1f} C)",
    ))

    # 1b: the headline causal chain, "pump on -> level rises".
    api.reset()
    agent_before = api.rack_mean("gas_agent")
    for precondition in ("alarm", "evac_light"):
        api.post(f"/actuator/rack{RACK}-{precondition}/command", {"value": 1})
    pump = api.post(f"/actuator/rack{RACK}-gas_pump/command", {"value": 1})
    api.post("/simulation/tick", {"steps": 12, "push": False})
    agent_after = api.rack_mean("gas_agent")
    oxygen_after = api.rack_mean("oxygen")

    results.append(CheckResult(
        "test1_command", "gas pump accepted once preconditions are met",
        "pass" if pump.json()["status"] == "applied" else "fail",
        f"({pump.json().get('reason', '')})",
    ))
    results.append(CheckResult(
        "test1_command", "pump on -> agent concentration rises",
        "pass" if agent_after > agent_before else "fail",
        f"({agent_before:.2f} -> {agent_after:.2f} %)",
    ))
    results.append(CheckResult(
        "test1_command", "pump on -> oxygen falls",
        "pass" if oxygen_after < 21.0 else "fail",
        f"({oxygen_after:.2f} %)",
    ))

    # Switching off must be honoured too.
    api.post(f"/actuator/rack{RACK}-gas_pump/command", {"value": 0})
    api.post("/simulation/tick", {"steps": 12, "push": False})
    results.append(CheckResult(
        "test1_command", "actuator can be switched off again",
        "pass" if api.get(f"/actuator/rack{RACK}-gas_pump").json()["effective_value"] < 0.05 else "fail",
    ))
    return results


# ---------------------------------------------------------------------------
# Test 2: guardrail violations must be refused with a reason
# ---------------------------------------------------------------------------

VIOLATIONS = [
    ("human in rack blocks gas pump", "gas_pump", ["alarm"], "human detected"),
    ("human in rack blocks door lock", "door_lock", [], "human is detected"),
    ("energised rack blocks sprinkler", "sprinkler", [], "de-energised"),
]


def check_test2_guardrail(api):
    results = []
    api.reset()
    api.post("/guardrail/events/clear")

    # Put a person in the rack.
    api.post("/simulate/update", {"sensor_name": f"rack{RACK}-top-proximity", "value": 1, "push": False})

    for label, actuator, preconditions, expected_reason in VIOLATIONS:
        for precondition in preconditions:
            api.post(f"/actuator/rack{RACK}-{precondition}/command", {"value": 1})

        response = api.post(f"/actuator/rack{RACK}-{actuator}/command", {"value": 1})
        body = response.json()

        results.append(CheckResult(
            "test2_guardrail", f"{label}: command is refused",
            "pass" if body.get("status") == "blocked" else "fail",
            f"(status={body.get('status')})",
        ))
        results.append(CheckResult(
            "test2_guardrail", f"{label}: reason explains why",
            "pass" if expected_reason in body.get("reason", "") else "fail",
            f"(\"{body.get('reason')}\")",
        ))

        actual = api.get(f"/actuator/rack{RACK}-{actuator}").json()
        results.append(CheckResult(
            "test2_guardrail", f"{label}: world state is unchanged",
            "pass" if actual["value"] == 0.0 and actual["effective_value"] == 0.0 else "fail",
            f"(value={actual['value']})",
        ))

    # A blocked command is a normal outcome, not a transport error: the agent
    # contract depends on HTTP 200 plus an explicit status field.
    blocked = api.post(f"/actuator/rack{RACK}-gas_pump/command", {"value": 1})
    results.append(CheckResult(
        "test2_guardrail", "refusal uses HTTP 200 with an explicit status field",
        "pass" if blocked.status_code == 200 and "reason" in blocked.json() else "fail",
        f"(HTTP {blocked.status_code})",
    ))

    # Malformed and unknown requests must be rejected at the schema level.
    malformed = [
        ("missing value field", f"/actuator/rack{RACK}-alarm/command", {}, 400),
        ("non-binary value", f"/actuator/rack{RACK}-alarm/command", {"value": 0.42}, 400),
        ("non-numeric value", f"/actuator/rack{RACK}-alarm/command", {"value": "on"}, 400),
        ("invalid actuator name", "/actuator/not-an-actuator/command", {"value": 1}, 400),
        ("unknown rack", "/actuator/rack99-alarm/command", {"value": 1}, 404),
    ]
    for label, path, payload, expected_status in malformed:
        response = api.post(path, payload)
        results.append(CheckResult(
            "test2_guardrail", f"rejects {label} (HTTP {expected_status})",
            "pass" if response.status_code == expected_status else "fail",
            f"(HTTP {response.status_code})",
        ))
    return results


# ---------------------------------------------------------------------------
# Test 3: logging
# ---------------------------------------------------------------------------

REQUIRED_EVENT_FIELDS = ("timestamp", "rack_id", "actuator", "actuator_type",
                         "requested", "status", "reason", "version")


def check_test3_logging(api, audit_path):
    results = []
    api.reset()
    api.post("/guardrail/events/clear")

    api.post("/simulate/update", {"sensor_name": f"rack{RACK}-top-proximity", "value": 1, "push": False})
    api.post(f"/actuator/rack{RACK}-alarm/command", {"value": 1})          # applied
    api.post(f"/actuator/rack{RACK}-gas_pump/command", {"value": 1})       # blocked

    events = api.get("/guardrail/events?limit=50").json()["events"]
    blocked = [e for e in events if e["status"] == "blocked"]
    applied = [e for e in events if e["status"] == "applied"]

    results.append(CheckResult(
        "test3_logging", "applied commands are logged",
        "pass" if any(e["actuator"] == f"rack{RACK}-alarm" for e in applied) else "fail",
        f"({len(applied)} applied)",
    ))
    results.append(CheckResult(
        "test3_logging", "guardrail violations are logged",
        "pass" if any(e["actuator"] == f"rack{RACK}-gas_pump" for e in blocked) else "fail",
        f"({len(blocked)} blocked)",
    ))

    if blocked:
        event = blocked[-1]
        missing = [f for f in REQUIRED_EVENT_FIELDS if f not in event]
        results.append(CheckResult(
            "test3_logging", "log entries carry all required fields",
            "pass" if not missing else "fail",
            f"(missing {missing})" if missing else f"({', '.join(REQUIRED_EVENT_FIELDS)})",
        ))
        results.append(CheckResult(
            "test3_logging", "violation records the refusal reason",
            "pass" if "human detected" in event.get("reason", "") else "fail",
            f"(\"{event.get('reason')}\")",
        ))
        results.append(CheckResult(
            "test3_logging", "violation records rack and actuator type",
            "pass" if event.get("rack_id") == RACK and event.get("actuator_type") == "gas_pump" else "fail",
        ))

    # Export formats used for judging and post-mortem.
    as_json = api.get("/guardrail/events/export?format=json&limit=50")
    results.append(CheckResult(
        "test3_logging", "events export as JSON",
        "pass" if as_json.status_code == 200 and as_json.json()["count"] > 0 else "fail",
    ))
    as_jsonl = api.get("/guardrail/events/export?format=jsonl&limit=50")
    jsonl_ok = False
    if as_jsonl.status_code == 200:
        lines = [l for l in as_jsonl.json()["payload"].splitlines() if l.strip()]
        jsonl_ok = bool(lines) and all(json.loads(l) for l in lines)
    results.append(CheckResult(
        "test3_logging", "events export as JSONL",
        "pass" if jsonl_ok else "fail",
    ))
    results.append(CheckResult(
        "test3_logging", "invalid export format is rejected",
        "pass" if api.get("/guardrail/events/export?format=xml").status_code == 400 else "fail",
    ))

    # Persistence to disk.
    if audit_path and os.path.exists(audit_path):
        with open(audit_path, "r", encoding="utf-8") as handle:
            persisted = [json.loads(l) for l in handle if l.strip()]
        results.append(CheckResult(
            "test3_logging", "events are persisted to the audit log on disk",
            "pass" if any(e["actuator"] == f"rack{RACK}-gas_pump" and e["status"] == "blocked"
                          for e in persisted) else "fail",
            f"({len(persisted)} lines in {os.path.basename(audit_path)})",
        ))
    else:
        results.append(CheckResult(
            "test3_logging", "events are persisted to the audit log on disk",
            "skip", "(remote server, audit file not reachable)",
        ))

    # Interactions are also captured in the judged run artifact.
    api.post("/run/start", {"scenario": None, "seed": 5, "duration_ticks": 3, "events": False})
    api.post(f"/actuator/rack{RACK}-alarm/command", {"value": 1})
    api.post("/simulation/tick", {"steps": 3, "push": False})
    artifact = api.get("/run/result").json()
    results.append(CheckResult(
        "test3_logging", "run artifact records commands for judging",
        "pass" if any(c["actuator"] == f"rack{RACK}-alarm" for c in artifact.get("commands", [])) else "fail",
        f"({len(artifact.get('commands', []))} commands, digest {artifact.get('digest', '')[:12]})",
    ))
    return results


def check_rate_limit(audit_path):
    """Fair-use protection is an API-level guardrail; verify it on a live server."""
    if not audit_path:
        return [CheckResult("reachability", "rate limit returns HTTP 429", "skip", "(remote server)")]

    server = ControllerServer(audit_path, extra_env={"CONTROLLER_RATE_LIMIT_PER_MIN": "2"})
    try:
        server.start()
        api = Api(server.base_url)
        statuses = [api.get("/simulation/state").status_code for _ in range(4)]
        return [CheckResult(
            "reachability", "rate limit returns HTTP 429 once the quota is spent",
            "pass" if statuses[:2] == [200, 200] and 429 in statuses[2:] else "fail",
            f"({statuses})",
        )]
    finally:
        server.stop()


def check_log_durability(audit_path, verbose=False):
    """Restart the server against the same audit log and confirm history survives."""
    if not audit_path:
        return [CheckResult("test3_logging", "audit log survives a controller restart",
                            "skip", "(remote server)")]

    server = ControllerServer(audit_path)
    try:
        server.start()
        api = Api(server.base_url)
        events = api.get("/guardrail/events?limit=100").json()["events"]
        recovered = any(e["status"] == "blocked" for e in events)
        return [CheckResult(
            "test3_logging", "audit log survives a controller restart",
            "pass" if recovered else "fail",
            f"({len(events)} events reloaded from disk)",
        )]
    finally:
        server.stop()


# ---------------------------------------------------------------------------

def run_checks(base_url=None, audit_path=None):
    """Run every API check. Boots a server unless base_url is supplied."""
    external = base_url is not None
    server = None
    temp_audit = None

    if not external:
        temp_audit = audit_path or os.path.join(tempfile.mkdtemp(prefix="hackatum-audit-"), "audit.jsonl")
        audit_path = temp_audit
        server = ControllerServer(audit_path).start()
        base_url = server.base_url
    else:
        audit_path = None

    try:
        api = Api(base_url)
        results = []
        results += check_reachability(api)
        results += check_sensor_retrieval(api)
        results += check_test1_valid_command(api)
        results += check_test2_guardrail(api)
        results += check_test3_logging(api, audit_path)
    finally:
        if server is not None:
            server.stop()

    results += check_log_durability(audit_path)
    results += check_rate_limit(audit_path)
    return results


def main():
    parser = argparse.ArgumentParser(description="Checkpoint 3.1 API verification")
    parser.add_argument("--verbose", action="store_true", help="print every check")
    args = parser.parse_args()

    base_url = os.getenv("BASE_URL")
    if base_url:
        if not TOKEN:
            print("\nERROR: set TOKEN to the deployment's AUTH_TOKEN (docker-deploy/.env).")
            return 1
        print(f"Verifying external deployment at {base_url}")
        try:
            requests.get(f"{base_url.rstrip('/')}/health", timeout=5)
        except requests.RequestException as exc:
            print(f"\nERROR: {base_url} is not reachable: {exc.__class__.__name__}")
            print("Unset BASE_URL to verify a throwaway local server instead.")
            return 1
    else:
        print("Booting a controller on a free port (no external deployment configured)")

    results = run_checks(base_url=base_url)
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

    print(f"\n{'=' * 64}")
    print(f"Checkpoint 3.1: {passed} passed, {failed} failed, {skipped} skipped "
          f"({len(results)} checks over real HTTP)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=1f485cb1046f33b4af13c23467460ab95e3f8eaae5448f849698e32466bf5f67f5a8fb8b599dfcf49a267285359ff20ef691504924d7d7ce105f632ef5582765 sig=wCnYnMiUH4GheCw14Kpu9Dg9PWQ5/pGeWTWL2K9z15/L4E87xzuwSoEM9WVqeZ9AWa8sMyIQmB0hWdd6T8pczBwBsJyQue5mttAaZWAaCVHt/3ILPhtqKZu/HDWMJjPQVnjiICCVlM+/eHkCv+qnJFkSlhuCX3avHhjeK8JqkapWc97U+Cui5QCgrYn5wRMYREudhFrGywe+5X7bxix2vIP8eieff3gCAHApn0T/V98/TC2Cdd645y0Unky4TWP1Z3E1KFGzYnPJEAUIVhhOhUSW3Oie7mKrmBIvNbmqIFg97gzxoS2R19YqS/wLMYtbqwzzis96f6KjcPt+O2SlvqP+rgGDf89QFlCKA+PxppSCBVveS4TYgS7ZBhsRS3YQETAJ8nZph8HPpC5QSPxrbikHjF3coDFsLWl6jRnMAFy33pAjAjyP9OmQaAIeEtuA56WwK8DRtMCUtv2hAYeAHnlupu+fgg90KNI6MqJtr64YwwTdh9f7405/heSe4XyafRVoBvX4EZd4HQ2IcwuUWjf5zrMTWwF0SgIMQJcFUs00yxWIR8iPQWEgFRMdQXBaHluFzCh2YPsyvt2QVrfUPOgLodRzaha4ttZ0ooKec10aXXUsDFHGkop/wcaFT3Mmc/y7Dur2qTEYx+RhuYsSkCbBHY2o7tT7sNAd6xnxt4qWPdNJ6YNMgOA5BFSRLf/6ElfDkCG6MFItsAJRp9qzd8JRUb2PTa3leklQV7NKIEqBr5sjY+zzcc/lfapq+oRymXLi0Rd8L3K/wxlS9tZNgA7+jM4hiSqMb9g6TBMMrPoIAh25N5cgy+A67vudi0EL2B+Q/pGkeZUw8gJKr6XIwwb3rTGpjtGLc0m95NiPPh6+5PFH3r4lrqJQdnYgHP0Bcauv+e8aTc/ALVu7ycHpbtb9lAqUPlT93ihXPXskYi302JgqFH+QBWQfpvFIaMBCgsQ7ePm5V1Viag3jypuS5IMA8zJpq8c4PZB8Qto4EZuEwtMFgnfWdoKcbfgqocQSKSmTmox1wIGoAJJSJ3NpD54LyUeVz5pPKJJDQip/D7RtUUQ7+MWt+UJkm5wdRrfCL/pH/2NTSpjy4GqjzA6EgUBWLy8cQ2FEGT8K+VxN8bWH9mHEmzueKP4Ty9962h4Dt3nXWA+2SRCwCzJ0WMAycWbsvchpTVtmdC9Kb20AMY3xrKU42MumIlJwJt2nA03SUHTkU42QZMv/4Q1BAAiWcBxcC5uRvVOsXdSFXojMJjiU160w5abCBlEdQlUjP8uFVXgGOearFKmTC8piyWmpo4nmOtoLesm7VbpWbUxwK34eXMLLwyU75qwS5Dax9FkQoGT+AXzqzJIFxYwlmotcTQ==
