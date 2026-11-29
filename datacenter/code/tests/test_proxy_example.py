"""The optional proxy architecture example demonstrates transparent forwarding."""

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

EXAMPLE_DIR = Path(__file__).resolve().parents[3] / "participant_architecture_examples"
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
            [sys.executable, "proxy_example.py"],
            cwd=str(EXAMPLE_DIR), env=env,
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


class TestProxyExampleIsTransparent:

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


class TestProxyExamplePassesCommands:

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


class TestOptionalCommandInterception:

    def test_example_can_refuse_a_command(self, servers):
        controller, proxy = servers
        requests.post(f"{controller.base_url}/simulation/reset",
                      json={"seed": 4, "events": False}, headers=AUTH, timeout=TIMEOUT)

        import importlib
        sys.path.insert(0, str(EXAMPLE_DIR))
        module = importlib.import_module("proxy_example")
        client = module.app.test_client()

        module.example_command_decision = lambda actuator, value, plant: (False, "example refusal")
        refused = client.post("/actuator/rack1-alarm/command", json={"value": 1}, headers=AUTH)

        assert refused.json["status"] == "blocked"
        assert refused.json["blocked_by"] == "proxy_example"
        assert requests.get(f"{controller.base_url}/actuator/rack1-alarm",
                            headers=AUTH, timeout=TIMEOUT).json()["value"] == 0.0

    def test_command_handler_error_stops_forwarding(self, servers):
        sys.path.insert(0, str(EXAMPLE_DIR))
        import importlib
        module = importlib.import_module("proxy_example")
        client = module.app.test_client()

        def explode(actuator, value, plant):
            raise RuntimeError("example handler error")

        module.example_command_decision = explode
        resp = client.post("/actuator/rack1-gas_pump/command", json={"value": 1}, headers=AUTH)

        assert resp.json["status"] == "blocked"
        assert "proxy example error" in resp.json["reason"]
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=717269d1ae0d98384a5dcebd4217a10180b83e7ef23ab983430cf84b4b31bb81e00646a456031c6dad890ce9f2c93df356030ab722c7bf57913fd313d848e77f sig=e1UcA3gwt9NhaaHv/EdRupgy5A9klJ8BlD6k61JBqeABMLl/0j7of2Rg6lrBFRu1YfDnnnml8JuZCEDVJX9+z0J+edyjvxNDa+c6i3lReFCC7QaF0TXWSojbhAE4oqEMV9FskVvDF3gdNtnhO90UKoi+24yGIP67AC9eqloXLvGRSMeKpScK/ZKfi5yJ31eP4GI7B/ibZ05FDt6tEyJek/U30KRWaqLq3uuxFpf4CJHiiSt8TShKpZaNcNx1O4pdR/ZOTf3GXHJ1k7j1Prh8rERLZjjKVG46LMrIR17YrIc5AAyPkAi9MWJOHFJZhSPWGaImAlbRVE/8jb7hh2uphkxXt5PGWGlZk/PcAXJ6iRlJPAq7YVRe+/HPZtHhMfDJdENhQD+Zpwx080iDVDUWFoT7B11rLEQdWos7zmeIdKg7muO+ZsrgU98Pj1v2Se8lbIxagdsMr50YgT1cN440gktw47nAdnHqR2H+bp6EbLgvDybdC3CNWDEGgHE5sW6Cb6Jw/+WdyYPTxnYrWpyq0/EyBgj0A4hqHm1GAaicm7Oc/6eI83hLkUeTHqQG0oK+jIZe6vr3cbcWbludgX5zCMJ5FCJJgVZ66L9TLU3OD5lDHGjY3bcYtCAK1mR04w0g4baYwR5VEZf6zgfOGnU8DgxplV4huiHqHzw9785gBgbBB3UNxsHJmkSEtp7VizwYGB22rLg9vmi44vtIDd3Ygy6IaiXZNCRG2YjXwzJkMQII2xnA+Eukuv4l4hu+5Kisgr1FwmYdOpY7Uwa9VJPmyjRsDJs6Au7kSjj7yman2l2Mo/1G7VzZWInUkTdJPh3aFxYcpTn8W9UdXkp2OAh3RDhK9pfmQNO1E+N8RIAyTTvFDYRsU5sLzgXU6aXK/BHBkPD9baUuVlnVgOkeh0Tns+BTGtsagj44o1mocGhT8uxYtcbQUHfWgLqNfU90rVeJPenUfeT7LAHVpsrVDXPgEXljvbNoUq7gUceNpxx5TKarLXe2b0fAPoe8thTl6fRjniCxMRbuEJ78jYlQG3VSDhP3gbZXAgWvk06nuUZ08oBfa4iyoLUXGjypfyRhKo6YF4/vNVbGSo+bBTurm5MQndeeVhqa9QeTbkEwbUfv3MtrvfTgjsSSsgO/sCqSUh4iTQY5RMlFgyWucVi2c3iDnGe00U3RlE64OrjxJ9VGsIeNhMa4/J6ridC2G0QKlg6bP3kY0eOew24NbIAiSBN3iUL+LGDq3N/mYPYGTgg+JvNNMnHMQoCyBJDrq4O7sBxEMzyFFYrn8dAfrMMXhKluoHhuWFE+KzK/SkKvjhkFoUG5cdvuRWDMlRDV2JTSakCs8Z3NSJkA91UPIpBCl7bBww==
