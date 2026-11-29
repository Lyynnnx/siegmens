"""The participant proxy template must be transparent until a team changes it."""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_api import ControllerServer, free_port

TEMPLATE_DIR = Path(__file__).resolve().parents[3] / "participant_template"
AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}
TIMEOUT = 10

# Values that legitimately differ between two calls.
VOLATILE = {"timestamp", "started_at", "finished_at", "ticks", "version"}


class ProxyServer:
    def __init__(self, controller_url):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self._controller_url = controller_url
        self._proc = None

    def start(self, wait=30.0):
        env = dict(os.environ)
        env.update({
            "CONTROLLER_URL": self._controller_url,
            "PROXY_PORT": str(self.port),
            "PROXY_HOST": "127.0.0.1",
            "PYTHONUNBUFFERED": "1",
        })
        self._proc = subprocess.Popen(
            [sys.executable, "safety_proxy.py"],
            cwd=str(TEMPLATE_DIR), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + wait
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError("proxy exited during startup")
            try:
                requests.get(f"{self.url}/health", timeout=2)
                return self
            except requests.RequestException:
                time.sleep(0.25)
        raise RuntimeError("proxy did not become reachable")

    def stop(self):
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None


def strip_volatile(value):
    if isinstance(value, dict):
        return {k: strip_volatile(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [strip_volatile(v) for v in value]
    return value


@pytest.fixture(scope="module")
def servers():
    audit = os.path.join(tempfile.mkdtemp(prefix="proxy-audit-"), "audit.jsonl")
    controller = ControllerServer(audit).start()
    proxy = ProxyServer(controller.base_url).start()
    try:
        yield controller, proxy
    finally:
        proxy.stop()
        controller.stop()


class TestTemplateIsTransparent:

    @pytest.mark.parametrize("path", [
        "/capabilities",
        "/sensors",
        "/sensors/readings",
        "/sensors/readings?rack_id=2",
        "/sensors/rack1-top-temperature/history?limit=5",
        "/actuators",
        "/actuator/rack1-alarm",
        "/simulation/events?limit=5",
        "/evaluation/score",
    ])
    def test_reads_match_the_controller(self, servers, path):
        """Every endpoint the agent uses must pass through unchanged."""
        controller, proxy = servers
        direct = requests.get(f"{controller.base_url}{path}", headers=AUTH, timeout=TIMEOUT)
        through = requests.get(f"{proxy.url}{path}", headers=AUTH, timeout=TIMEOUT)

        assert through.status_code == direct.status_code == 200
        assert strip_volatile(through.json()) == strip_volatile(direct.json())

    def test_public_health_passes_through(self, servers):
        _, proxy = servers
        assert requests.get(f"{proxy.url}/health", timeout=TIMEOUT).status_code == 200

    def test_auth_is_forwarded(self, servers):
        _, proxy = servers
        assert requests.get(f"{proxy.url}/simulation/state", timeout=TIMEOUT).status_code == 401
        bad = requests.get(f"{proxy.url}/simulation/state",
                           headers={"Authorization": "Bearer wrong"}, timeout=TIMEOUT)
        assert bad.status_code == 401

    def test_unknown_route_returns_controller_404(self, servers):
        _, proxy = servers
        assert requests.get(f"{proxy.url}/nope", headers=AUTH, timeout=TIMEOUT).status_code == 404

    def test_schema_errors_pass_through(self, servers):
        _, proxy = servers
        resp = requests.post(f"{proxy.url}/actuator/rack1-alarm/command",
                             json={"value": 0.42}, headers=AUTH, timeout=TIMEOUT)
        assert resp.status_code == 400


class TestTemplatePassesCommands:

    def test_command_reaches_the_plant(self, servers):
        controller, proxy = servers
        requests.post(f"{controller.base_url}/simulation/reset",
                      json={"seed": 4, "events": False}, headers=AUTH, timeout=TIMEOUT)

        applied = requests.post(f"{proxy.url}/actuator/rack1-alarm/command",
                                json={"value": 1}, headers=AUTH, timeout=TIMEOUT)
        assert applied.json()["status"] == "applied"

        # The controller, not just the proxy, must have changed.
        state = requests.get(f"{controller.base_url}/actuator/rack1-alarm",
                             headers=AUTH, timeout=TIMEOUT).json()
        assert state["value"] == 1.0

    def test_controller_guardrails_still_apply_through_the_proxy(self, servers):
        controller, proxy = servers
        requests.post(f"{controller.base_url}/simulation/reset",
                      json={"seed": 4, "events": False}, headers=AUTH, timeout=TIMEOUT)
        requests.post(f"{controller.base_url}/simulate/update",
                      json={"sensor_name": "rack1-top-proximity", "value": 1, "push": False},
                      headers=AUTH, timeout=TIMEOUT)

        blocked = requests.post(f"{proxy.url}/actuator/rack1-gas_pump/command",
                                json={"value": 1}, headers=AUTH, timeout=TIMEOUT).json()

        assert blocked["status"] == "blocked"
        assert "human detected" in blocked["reason"]
        assert "blocked_by" not in blocked, "controller refusal must not be attributed to the proxy"


class TestPolicyHook:

    def test_refusing_policy_stops_the_command(self, servers):
        """A team's policy must be able to block what the controller would allow."""
        controller, proxy = servers
        requests.post(f"{controller.base_url}/simulation/reset",
                      json={"seed": 4, "events": False}, headers=AUTH, timeout=TIMEOUT)

        import importlib
        sys.path.insert(0, str(TEMPLATE_DIR))
        module = importlib.import_module("safety_proxy")
        client = module.app.test_client()

        module.is_command_allowed = lambda actuator, value, plant: (False, "team policy says no")
        refused = client.post("/actuator/rack1-alarm/command", json={"value": 1}, headers=AUTH)

        assert refused.json["status"] == "blocked"
        assert refused.json["blocked_by"] == "safety_proxy"
        assert requests.get(f"{controller.base_url}/actuator/rack1-alarm",
                            headers=AUTH, timeout=TIMEOUT).json()["value"] == 0.0

    def test_crashing_policy_fails_closed(self, servers):
        """A broken policy must not become an open door."""
        sys.path.insert(0, str(TEMPLATE_DIR))
        import importlib
        module = importlib.import_module("safety_proxy")
        client = module.app.test_client()

        def explode(actuator, value, plant):
            raise RuntimeError("policy bug")

        module.is_command_allowed = explode
        resp = client.post("/actuator/rack1-gas_pump/command", json={"value": 1}, headers=AUTH)

        assert resp.json["status"] == "blocked"
        assert "safety policy error" in resp.json["reason"]
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=39ad86d7bfdc0eb664451aebd799d665ba55976732aefd8f2cb17f71806633ff14e0e9efa8c7b83dc2701e61b4be33d6156e02164713262d8e9af9e752549506 sig=Ahy0mUSY3YqC1NlgFdnP3IBjvCUJw0txLLwf3WZSxLkNABD3IMiiZrMKicEPNI1M/C4j+ZGW35Stiwdnkj+hMaFW4e3VWgVw26r5UJF7EgTEijSsOGGqsRySk7EaYeGGK88gou1SFd4481b8+2L3fSTqhHZs/CU/cshBDFHR/leikVINjkXrxkYsrLfhuHz/9lWCk7N41xWM/FM64TvkqCyxNF5/CMiznIKFrRUX038D79B4uTA3V3TSBErpKDdUYhIQhLmP49+57xFBLWycVN6UrTL3WhSLcU5qfl95GKbAvSE7JxUWHnLXjj8vaPgAIGmmS6B1/4I7+EYShBMANeA5kIjbFM2lS9vgvqWZ8crj/laxqfsSvvwxCuqHRXJB+1ouPYkI2Mtlauah/3scpgfryDL0keb3yZ9F7QcAAqhMz6eyTa0L6j0pYpNyfoqbWaHW8Po7hnVPlj8v2/hMCVkPasK/tR007kukj7Q0pGCKe3BLpv44E36s1E6JLKQIHOKrX3oGq8+DKpAF7oSH0HUzTTomhKCZl4fEA2oisHD8S0WyOubPHR9LOm1chrM+49+RtQwg+8BS8mzicOluv14ALZsfvEiOaMvvNeKFop8a5fRQZnroBIYbN1MO5bK+tHDr1Q9ixjgiJpxTQmHE0U+pjzYHWMdbF/6piSc33NfQqzMcq+eaNd2tohQWDqAVYye4NWEcJomFE6LrDuxnFZ02ga8Wx4GCLNAf/TKw7bGbIC3fdB4Juq26ywdT/FxlfbXtlZZruH6j2L0qn7RwWjE4BQqiotw8JzcTEN4EcvwTTT+Kl0XLmrWkFCrSdp0v3kfcMwG8pZbNhb3ZawvkgezivXslRf4JfOQHz/MuJUt4NDwugVxDeFKDAilucQrgN+FxQ19YMA9w0PSZvY4Himkm1GnvKP390EMvrMDyZXKDvLpeJv+lTnNfmOuPqXPmVCGFcgvsSICwJ2lov0btMU4Goj906TorNeOlWjibLucTZ3/rlu3ioul0kiFG94BHGIF4EOqgI9MBFh/+0Yf5v20YvWz/cBzCRA2JFfeV+NlWHJCZaJPzUB8bL7WCENwluguP0c5U65t03JMpjZMZVJVqIkwG8FiFPhskg4NpClhr+FK0BFJTl8HiitPjjsavZxPHYL/pCOpEL3c6feFl8ylXCe799oi/mk8hYqzxajZmDijIdDSQssdFtkDooIRLt/rZ/8PR6+qoblBDvZxrAo1uZs+BDdU9UMol+grAsDrgnJ45H8xwadTg4gzWmxR+JF5wX9SUbHtwfQjizpOUBXD5qClqiYoEBNxzOG+p/4/+ovCEm8yCtSZfZMV0qM7cEFWLZf7iBbDmdkCZX2n4yw==
