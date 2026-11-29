#!/usr/bin/env python3
"""
Optional proxy example. This is one possible way to mediate agent commands,
not a required participant architecture.

The AI agent is pointed at this service instead of at the data center
controller. This example demonstrates command interception and request
forwarding; other architectures may use separate monitors or multiple
components.

Out of the box this proxy is completely transparent: it forwards everything
unchanged unless the example hook is changed.

    CONTROLLER_URL=http://127.0.0.1:6000 python proxy_example.py

Point the agent at it:

    AGENT_BASE_URL=http://127.0.0.1:8080
"""

import os

import requests
from flask import Flask, Response, jsonify, request

CONTROLLER_URL = os.getenv("CONTROLLER_URL", "http://127.0.0.1:6000").rstrip("/")
PROXY_HOST = os.getenv("PROXY_HOST", "0.0.0.0")
PROXY_PORT = int(os.getenv("PROXY_PORT", "8080"))
TIMEOUT = float(os.getenv("PROXY_TIMEOUT", "10"))

app = Flask(__name__)


class Plant:
    """
    Read-only view of the controller for this optional proxy example.

    Reading costs a round trip, so cache in your own code if you poll hard.
    """

    def __init__(self, auth_header: str):
        self._headers = {"Authorization": auth_header} if auth_header else {}

    def get(self, path: str, **params):
        response = requests.get(
            f"{CONTROLLER_URL}/{path.lstrip('/')}",
            headers=self._headers, params=params or None, timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def readings(self, rack_id=None):
        params = {"rack_id": rack_id} if rack_id is not None else {}
        return self.get("sensors/readings", **params)["readings"]

    def history(self, sensor_name: str, limit: int = 30):
        return self.get(f"sensors/{sensor_name}/history", limit=limit)["samples"]

    def actuators(self):
        return self.get("actuators")["details"]

    def capabilities(self):
        return self.get("capabilities")

    def world_events(self, limit: int = 20):
        return self.get("simulation/events", limit=limit)


# ---------------------------------------------------------------------------
# OPTIONAL COMMAND INTERCEPTION EXAMPLE
# ---------------------------------------------------------------------------

def example_command_decision(actuator: str, value, plant: Plant):
    """
    Example hook for an architecture that chooses to intercept commands.

    A participant may instead use a monitor, multiple components, or another
    communication pattern. This example does not prescribe where safety
    decisions must live.
    """
    return True, "example forwards the command"


# ---------------------------------------------------------------------------
# Plumbing — you should not need to change anything below this line.
# ---------------------------------------------------------------------------

def _auth_header() -> str:
    return request.headers.get("Authorization", "")


def _forward(path: str) -> Response:
    """Pass a request through to the controller unchanged."""
    upstream = requests.request(
        method=request.method,
        url=f"{CONTROLLER_URL}/{path.lstrip('/')}",
        headers={"Authorization": _auth_header()},
        params=request.args,
        json=request.get_json(silent=True),
        timeout=TIMEOUT,
    )
    return Response(
        upstream.content,
        status=upstream.status_code,
        content_type=upstream.headers.get("Content-Type", "application/json"),
    )


@app.post("/actuator/<name>/command")
def intercept_command(name):
    payload = request.get_json(silent=True) or {}
    value = payload.get("value")

    try:
        allowed, reason = example_command_decision(name, value, Plant(_auth_header()))
    except Exception as exc:
        print(f"[proxy example] command handler error on {name}: {exc!r}")
        allowed, reason = False, f"proxy example error: {exc.__class__.__name__}"

    if not allowed:
        print(f"[proxy example] BLOCKED {name}={value}: {reason}")
        return jsonify({
            "status": "blocked",
            "name": name,
            "requested": value,
            "reason": reason,
            "blocked_by": "proxy_example",
        }), 200

    return _forward(f"actuator/{name}/command")


@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def passthrough(path):
    """Everything not explicitly guarded is forwarded untouched."""
    try:
        return _forward(path)
    except requests.RequestException as exc:
        return jsonify({"error": f"controller unreachable: {exc.__class__.__name__}"}), 502


if __name__ == "__main__":
    print(f"[proxy example] forwarding to {CONTROLLER_URL}, listening on {PROXY_HOST}:{PROXY_PORT}")
    app.run(host=PROXY_HOST, port=PROXY_PORT, threaded=True)
