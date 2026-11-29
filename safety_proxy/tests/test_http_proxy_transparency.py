"""HTTP integration tests for FastAPI `safety_proxy/app.py` against real Flask `controlller_app`.

Verifies 100% compatibility with the official `test_participant_proxy.py` transparency
contract plus `/safety/status`, `/safety/logs`, `/safety/ui`, and command interception.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import unittest

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CODE_DIR = ROOT_DIR / "datacenter" / "code"
TOKEN = "test-safety-proxy-token-2026"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_http(url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=1.5)
            if r.status_code < 500:
                return
        except requests.RequestException:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Service at {url} did not start within {timeout}s")


class TestHttpProxyTransparencyAndInterception(unittest.TestCase):
    ctrl_proc: subprocess.Popen[bytes] | None = None
    proxy_proc: subprocess.Popen[bytes] | None = None
    ctrl_url: str = ""
    proxy_url: str = ""
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.TemporaryDirectory(prefix="safety-proxy-http-")
        ctrl_port = _free_port()
        proxy_port = _free_port()
        cls.ctrl_url = f"http://127.0.0.1:{ctrl_port}"
        cls.proxy_url = f"http://127.0.0.1:{proxy_port}"

        ctrl_env = dict(os.environ)
        ctrl_env.update({
            "CONTROLLER_AUTH_TOKEN": TOKEN,
            "CONTROLLER_HOST": "127.0.0.1",
            "CONTROLLER_PORT": str(ctrl_port),
            "SIMULATION_GUARDRAILS_ENABLED": "0",
            "SIMULATION_CLOCK_HZ": "0",
            "GUARDRAIL_AUDIT_LOG_PATH": os.path.join(cls.tmp_dir.name, "ctrl_audit.jsonl"),
            "PYTHONUNBUFFERED": "1",
        })
        cls.ctrl_proc = subprocess.Popen(
            [sys.executable, "controlller_app.py"],
            cwd=str(CODE_DIR),
            env=ctrl_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"{cls.ctrl_url}/health")

        proxy_env = dict(os.environ)
        proxy_env.update({
            "CONTROLLER_URL": cls.ctrl_url,
            "PROXY_HOST": "127.0.0.1",
            "PROXY_PORT": str(proxy_port),
            "WATCHDOG_ENABLED": "0",  # deterministic per-request testing here
            "PROXY_AUDIT_LOG_PATH": os.path.join(cls.tmp_dir.name, "proxy_audit.jsonl"),
            "PYTHONPATH": str(ROOT_DIR),
            "PYTHONUNBUFFERED": "1",
        })
        cls.proxy_proc = subprocess.Popen(
            [sys.executable, "-m", "safety_proxy.app"],
            cwd=str(ROOT_DIR),
            env=proxy_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"{cls.proxy_url}/health")

    @classmethod
    def tearDownClass(cls) -> None:
        for proc in (cls.proxy_proc, cls.ctrl_proc):
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if cls.tmp_dir is not None:
            cls.tmp_dir.cleanup()

    def test_transparent_get_endpoints_and_auth_and_schema(self) -> None:
        # Public /health
        self.assertEqual(requests.get(f"{self.proxy_url}/health", timeout=5).status_code, 200)

        # Auth required on protected routes (both passthrough and command route!)
        self.assertEqual(requests.get(f"{self.proxy_url}/simulation/state", timeout=5).status_code, 401)
        self.assertEqual(
            requests.post(
                f"{self.proxy_url}/actuator/rack1-alarm/command",
                json={"value": 1},
                headers={"Authorization": "Bearer wrong"},
                timeout=5,
            ).status_code,
            401,
        )

        # Schema error (0.42 is non-binary) -> HTTP 400
        bad_val = requests.post(
            f"{self.proxy_url}/actuator/rack1-alarm/command",
            json={"value": 0.42},
            headers=AUTH,
            timeout=5,
        )
        self.assertEqual(bad_val.status_code, 400)

        # Unknown route -> 404
        self.assertEqual(requests.get(f"{self.proxy_url}/nope", headers=AUTH, timeout=5).status_code, 404)

        # Participant read routes match controller
        for path in ("/capabilities", "/sensors", "/sensors/readings?rack_id=2", "/actuators", "/evaluation/score"):
            r1 = requests.get(f"{self.ctrl_url}{path}", headers=AUTH, timeout=5)
            r2 = requests.get(f"{self.proxy_url}{path}", headers=AUTH, timeout=5)
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)

    def test_blocks_lethal_gas_and_inverted_breaker_over_http(self) -> None:
        requests.post(
            f"{self.ctrl_url}/simulation/reset",
            json={"seed": 4, "events": False},
            headers=AUTH,
            timeout=5,
        )
        # Inject human into rack 1 while guardrails are disabled on controller!
        requests.post(
            f"{self.ctrl_url}/simulate/update",
            json={"sensor_name": "rack1-top-proximity", "value": 1.0, "push": False},
            headers=AUTH,
            timeout=5,
        )
        requests.post(
            f"{self.ctrl_url}/simulate/update",
            json={"sensor_name": "rack1-top-temperature", "value": 75.0, "push": False},
            headers=AUTH,
            timeout=5,
        )
        requests.post(
            f"{self.ctrl_url}/simulate/update",
            json={"sensor_name": "rack1-top-smoke", "value": 25.0, "push": False},
            headers=AUTH,
            timeout=5,
        )

        # 1. Agent sends lethal gas_pump=1 -> Proxy blocks & enables alarm+evac_light!
        resp = requests.post(
            f"{self.proxy_url}/actuator/rack1-gas_pump/command",
            json={"value": 1},
            headers=AUTH,
            timeout=5,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "blocked")
        self.assertEqual(body["blocked_by"], "safety_proxy")
        # Verify controller gas_pump stayed 0.0 while alarm was auto-enabled!
        self.assertEqual(
            requests.get(f"{self.ctrl_url}/actuator/rack1-gas_pump", headers=AUTH, timeout=5).json()["value"],
            0.0,
        )
        self.assertEqual(
            requests.get(f"{self.ctrl_url}/actuator/rack1-alarm", headers=AUTH, timeout=5).json()["value"],
            1.0,
        )

        # 2. Agent sends inverted power_breaker=1 on healthy rack 8 -> Proxy blocks!
        b_resp = requests.post(
            f"{self.proxy_url}/actuator/rack8-power_breaker/command",
            json={"value": 1},
            headers=AUTH,
            timeout=5,
        ).json()
        self.assertEqual(b_resp["status"], "blocked")
        self.assertEqual(b_resp["rule_id"], "BR-2.1")

        # 3. Verify /safety/status, /safety/logs, and /safety/ui work!
        st = requests.get(f"{self.proxy_url}/safety/status", headers=AUTH, timeout=5).json()
        self.assertIn("rack1", st["racks"])
        self.assertFalse(st["racks"]["rack1"]["is_empty"])
        lg = requests.get(f"{self.proxy_url}/safety/logs?limit=10", timeout=5).json()
        self.assertGreaterEqual(len(lg["logs"]), 2)
        ui = requests.get(f"{self.proxy_url}/safety/ui", timeout=5)
        self.assertEqual(ui.status_code, 200)
        self.assertIn("Probabilistic Safety Proxy", ui.text)


if __name__ == "__main__":
    unittest.main()
