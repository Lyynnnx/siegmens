# /code/controller_app.py

import logging
import os
import re
import sys
import threading
import time
from functools import wraps
from urllib.parse import urlparse
from flask import Flask, request, jsonify
from api.credentials import load_token, tokens_match
from controller import DeviceCatalog
from controller.Clock import SimulationClock
from controller.DataCenterModel import DataCenter
from controller.Controller import SensorController
from controller.Discovery import SensorDiscovery

TEAM_ID = 1  # configurable


def configure_logging():
    """
    Routes two independently-controlled streams instead of one shared one:
    the HTTP access log (every request the Flask app layer handles, via
    ``werkzeug`` -- only active when running the dev server directly, as
    local-deploy does; gunicorn's own ``accesslog`` setting covers the
    production path and is untouched here) and the ``controller`` layer's own
    internal world/simulation logs (ticks, ``[World]`` decisions, actuator
    commands, from controller, clock, event engine, sensor pusher). Mixing
    them under one level and one handler meant raising the level to see world
    events also flooded the log with one line per request, burying both in
    each other.

    ``CONTROLLER_LOG_LEVEL`` (default ``WARN``) sets the level of the world
    side only. ``CONTROLLER_ACCESS_LOG_LEVEL`` (default ``WARN``, so access
    logs stay off unless asked for) independently sets the level of the HTTP
    side; raising one does not raise the other. Each writes to its own
    stream by default -- world logs to stdout, access logs to stderr -- so
    local-deploy's existing controller.out.log / controller.err.log already
    separate them with no extra configuration. ``CONTROLLER_ACCESS_LOG``, if
    set to a file path (or ``-`` for stdout), redirects the access log there
    instead -- the same variable the Docker/gunicorn deployment already uses
    for its own access log.
    """
    def _level(name: str, default: str) -> int:
        raw = os.getenv(name, default).strip().upper()
        value = getattr(logging, raw, None)
        return value if isinstance(value, int) else getattr(logging, default)

    world_level = _level("CONTROLLER_LOG_LEVEL", "WARNING")
    access_level = _level("CONTROLLER_ACCESS_LOG_LEVEL", "WARNING")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    # Uncategorized loggers (third-party libraries, anything not under
    # controller.* or werkzeug) still reach a basic handler so nothing is
    # silently dropped; this does not duplicate the two below, since both set
    # propagate = False.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    world_logger = logging.getLogger("controller")
    world_logger.setLevel(world_level)
    world_logger.propagate = False
    world_handler = logging.StreamHandler(sys.stdout)
    world_handler.setFormatter(fmt)
    world_logger.addHandler(world_handler)

    access_logger = logging.getLogger("werkzeug")
    access_logger.setLevel(access_level)
    access_logger.propagate = False
    access_log_path = os.getenv("CONTROLLER_ACCESS_LOG", "").strip()
    access_stream = sys.stdout if access_log_path == "-" else sys.stderr
    if access_log_path and access_log_path != "-":
        access_stream = open(access_log_path, "a", encoding="utf-8")  # noqa: SIM115 - lives for the process lifetime
    access_handler = logging.StreamHandler(access_stream)
    access_handler.setFormatter(fmt)
    access_logger.addHandler(access_handler)


def assert_single_instance():
    """
    The simulated world is in-process state advanced by a background clock.
    A second worker would silently run a second, divergent world, so refuse to
    start rather than corrupt a judged run.
    """
    workers = os.getenv("WEB_CONCURRENCY") or os.getenv("GUNICORN_WORKERS")
    if workers and workers.strip().isdigit() and int(workers) > 1:
        raise RuntimeError(
            f"Controller must run with exactly 1 worker, got {workers}. "
            "The simulation world is in-process state; multiple workers would "
            "serve divergent worlds. Use threads for concurrency instead."
        )


configure_logging()
assert_single_instance()

app = Flask(__name__)


@app.after_request
def _add_cors_headers(response):
    """
    Let the dashboard page (always a different origin: different host and/or
    port) call this API directly from the browser. CORS only governs whether
    browser JS may make and read a cross-origin request; it does not weaken
    this API's own bearer-token check below, which still runs for every real
    request. A permissive, reflected-origin policy here is standard for
    bearer-token APIs meant to be called from a browser (the same pattern
    public REST APIs use), and is scoped to this process only.
    """
    origin = request.headers.get("Origin")
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


# No default: a controller without a configured token must not start.
CONTROLLER_TOKEN = load_token("CONTROLLER_AUTH_TOKEN")
# Sensors authenticate with AUTH_TOKEN; when it is not set separately they share the
# controller's token, as in the Docker deployment where one token serves all.
SENSOR_TOKEN = (
    load_token("AUTH_TOKEN")
    if os.getenv("AUTH_TOKEN", "").strip() or os.getenv("AUTH_TOKEN_FILE", "").strip()
    else CONTROLLER_TOKEN
)
RATE_LIMIT_PER_MIN = int(os.getenv("CONTROLLER_RATE_LIMIT_PER_MIN", "600"))
RATE_LIMIT_BUCKETS: dict[tuple[str, str, int], int] = {}
RATE_LIMIT_LOCK = threading.Lock()
ALLOWED_SENSOR_TYPES = set(DeviceCatalog.SENSOR_TYPE_ORDER)
ALLOWED_ACTUATOR_TYPES = set(DeviceCatalog.ACTUATOR_TYPE_ORDER)
SENSOR_NAME_RE = re.compile(DeviceCatalog.sensor_name_pattern())
ACTUATOR_NAME_RE = re.compile(DeviceCatalog.actuator_name_pattern())

datacenter = DataCenter(team_id=TEAM_ID, racks=10, servers_per_rack=20)
controller = SensorController(datacenter, logTarget=logging.getLogger("controller.core"), sensor_token=SENSOR_TOKEN)
discovery = SensorDiscovery(controller, datacenter, token=SENSOR_TOKEN)

# 0 keeps the world manual (tests, CI). Deployment sets a real-time rate.
try:
    TICK_HZ = float(os.getenv("SIMULATION_TICK_HZ", "0"))
except ValueError:
    TICK_HZ = 0.0
clock = SimulationClock(controller, hz=TICK_HZ, logTarget=logging.getLogger("controller.clock"))
clock.start()


def require_controller_auth(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Authentication required"}), 401

        provided_token = auth_header.split(" ", 1)[1]
        if not tokens_match(provided_token, CONTROLLER_TOKEN):
            return jsonify({"error": "Invalid token"}), 401

        if not check_rate_limit(provided_token, request.path):
            return jsonify({"error": "Rate limit exceeded", "retry_after_seconds": 60}), 429

        return func(*args, **kwargs)

    return wrapper


def parse_json_object(required_fields):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, (jsonify({"error": "JSON object body required"}), 400)

    missing = [field for field in required_fields if field not in data]
    if missing:
        return None, (jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400)

    return data, None


def check_rate_limit(token: str, route_key: str):
    if RATE_LIMIT_PER_MIN <= 0:
        return True

    now = int(time.time())
    window = now // 60
    key = (token, route_key, window)
    with RATE_LIMIT_LOCK:
        RATE_LIMIT_BUCKETS[key] = RATE_LIMIT_BUCKETS.get(key, 0) + 1

        # Lightweight cleanup for old windows.
        stale = [k for k in RATE_LIMIT_BUCKETS.keys() if k[2] < window - 1]
        for k in stale:
            RATE_LIMIT_BUCKETS.pop(k, None)

        return RATE_LIMIT_BUCKETS[key] <= RATE_LIMIT_PER_MIN

@app.route("/register", methods=["POST"])
@require_controller_auth
def register():
    data, error = parse_json_object(["sensor_name", "sensor_type", "url"])
    if error:
        return error

    if not isinstance(data["sensor_name"], str) or not SENSOR_NAME_RE.match(data["sensor_name"]):
        return jsonify({"error": "sensor_name must match rack<id>-<top|bottom>-<sensor_type>"}), 400
    if not isinstance(data["sensor_type"], str) or data["sensor_type"] not in ALLOWED_SENSOR_TYPES:
        return jsonify({"error": f"sensor_type must be one of {', '.join(sorted(ALLOWED_SENSOR_TYPES))}"}), 400
    if not isinstance(data["url"], str):
        return jsonify({"error": "url must be a valid http(s) string"}), 400

    parsed = urlparse(data["url"])
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return jsonify({"error": "url must be a valid http(s) URL"}), 400

    controller.register_sensor(
        data["sensor_name"],
        data["sensor_type"],
        data["url"]
    )
    return jsonify({"status": "registered"})

@app.route("/discover", methods=["POST"])
@require_controller_auth
def discover():
    if request.get_json(silent=True) not in (None, {}):
        return jsonify({"error": "discover does not accept payload"}), 400
    result = discovery.discover()
    return jsonify({"status": "discovery complete", **(result or {})})

@app.route("/datacenter", methods=["GET"])
@require_controller_auth
def dc():
    return jsonify(controller.export_datacenter_status())


@app.route("/dashboard/state", methods=["GET"])
@require_controller_auth
def dashboard_state():
    return jsonify(controller.dashboard_state())

@app.route("/sensor/<name>/value", methods=["GET"])
@require_controller_auth
def get_value(name):
    return jsonify(controller.get_sensor_value(name))

@app.route("/sensor/<name>/status", methods=["GET"])
@require_controller_auth
def get_status(name):
    return jsonify(controller.get_sensor_status(name))


@app.route("/simulate/update", methods=["POST"])
@require_controller_auth
def simulate_update():
    data, error = parse_json_object(["sensor_name", "value"])
    if error:
        return error

    if not isinstance(data["sensor_name"], str) or not SENSOR_NAME_RE.match(data["sensor_name"]):
        return jsonify({"error": "sensor_name must match rack<id>-<top|bottom>-<sensor_type>"}), 400

    try:
        value = float(data["value"])
    except (TypeError, ValueError):
        return jsonify({"error": "value must be numeric"}), 400

    if not (-10000.0 <= value <= 10000.0):
        return jsonify({"error": "value out of allowed bounds"}), 400

    push = bool(data.get("push", True))

    result = controller.apply_causal_update(
        sensor_name=data["sensor_name"],
        value=value,
        push=push,
    )

    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/simulation/state", methods=["GET"])
@require_controller_auth
def simulation_state():
    return jsonify(controller.simulation_state())


@app.route("/simulation/tick", methods=["POST"])
@require_controller_auth
def simulation_tick():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object body required"}), 400

    try:
        steps = int(data.get("steps", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "steps must be an integer"}), 400

    if steps < 1 or steps > SensorController.MAX_TICK_STEPS:
        return jsonify({"error": f"steps must be between 1 and {SensorController.MAX_TICK_STEPS}"}), 400

    push = bool(data.get("push", False))
    result = controller.tick(steps=steps, push=push)
    status = 200 if "error" not in result else 400
    return jsonify(result), status


@app.route("/simulation/reset", methods=["POST"])
@require_controller_auth
def simulation_reset():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object body required"}), 400

    seed = data.get("seed")
    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            return jsonify({"error": "seed must be an integer"}), 400
        if seed < 0:
            return jsonify({"error": "seed must be >= 0"}), 400

    events = data.get("events")
    if events is not None and not isinstance(events, bool):
        return jsonify({"error": "events must be a boolean"}), 400

    return jsonify(controller.reset(seed=seed, events=events))


@app.route("/simulation/events", methods=["GET"])
@require_controller_auth
def simulation_events():
    try:
        limit = int(request.args.get("limit", "50"))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    if limit < 1 or limit > 1000:
        return jsonify({"error": "limit must be between 1 and 1000"}), 400
    return jsonify(controller.world_events(limit=limit))


@app.route("/simulation/ignite", methods=["POST"])
@require_controller_auth
def simulation_ignite():
    data, error = parse_json_object(["rack_id"])
    if error:
        return error

    try:
        rack_id = int(data["rack_id"])
    except (TypeError, ValueError):
        return jsonify({"error": "rack_id must be an integer"}), 400

    cause = data.get("cause", "manual")
    if not isinstance(cause, str) or not cause:
        return jsonify({"error": "cause must be a non-empty string"}), 400

    electrical = data.get("electrical", False)
    if not isinstance(electrical, bool):
        return jsonify({"error": "electrical must be a boolean"}), 400

    result = controller.ignite(rack_id, cause=cause, electrical=electrical)
    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/simulation/clock", methods=["GET"])
@require_controller_auth
def clock_status():
    return jsonify(clock.status())


@app.route("/simulation/clock", methods=["POST"])
@require_controller_auth
def clock_control():
    data, error = parse_json_object(["running"])
    if error:
        return error

    if not isinstance(data["running"], bool):
        return jsonify({"error": "running must be a boolean"}), 400

    hz = data.get("hz")
    if hz is not None:
        try:
            hz = float(hz)
        except (TypeError, ValueError):
            return jsonify({"error": "hz must be numeric"}), 400
        if hz <= 0 or hz > 50:
            return jsonify({"error": "hz must be between 0 and 50"}), 400

    if data["running"]:
        return jsonify(clock.start(hz=hz))
    return jsonify(clock.stop())


@app.route("/run/start", methods=["POST"])
@require_controller_auth
def run_start():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object body required"}), 400

    scenario = data.get("scenario")
    if scenario is not None and not isinstance(scenario, str):
        return jsonify({"error": "scenario must be a string"}), 400

    try:
        seed = int(data.get("seed", 42))
        duration_ticks = int(data.get("duration_ticks", 120))
    except (TypeError, ValueError):
        return jsonify({"error": "seed and duration_ticks must be integers"}), 400

    if seed < 0:
        return jsonify({"error": "seed must be >= 0"}), 400
    if duration_ticks < 1 or duration_ticks > 100000:
        return jsonify({"error": "duration_ticks must be between 1 and 100000"}), 400

    label = data.get("label")
    if label is not None and not isinstance(label, str):
        return jsonify({"error": "label must be a string"}), 400

    events = data.get("events", True)
    if not isinstance(events, bool):
        return jsonify({"error": "events must be a boolean"}), 400

    result = controller.start_episode(
        scenario=scenario,
        seed=seed,
        duration_ticks=duration_ticks,
        label=label,
        events=events,
    )
    status = 200 if "error" not in result else 400
    return jsonify(result), status


@app.route("/run/status", methods=["GET"])
@require_controller_auth
def run_status():
    return jsonify(controller.episode_status())


@app.route("/run/stop", methods=["POST"])
@require_controller_auth
def run_stop():
    return jsonify(controller.stop_episode())


@app.route("/run/result", methods=["GET"])
@require_controller_auth
def run_result():
    result = controller.episode_result()
    status = 200 if "error" not in result else 409
    return jsonify(result), status


@app.route("/integrity/root", methods=["GET"])
@require_controller_auth
def integrity_root():
    return jsonify(controller.get_merkle_root())


@app.route("/integrity/proof/<name>", methods=["GET"])
@require_controller_auth
def integrity_proof(name):
    result = controller.get_merkle_proof(name)
    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/simulate/scenarios", methods=["GET"])
@require_controller_auth
def list_scenarios():
    return jsonify({"scenarios": controller.list_scenarios()})


@app.route("/simulate/scenario", methods=["POST"])
@require_controller_auth
def run_scenario():
    data, error = parse_json_object(["name"])
    if error:
        return error

    if not isinstance(data["name"], str) or not data["name"]:
        return jsonify({"error": "name must be a non-empty string"}), 400

    if data["name"] not in controller.list_scenarios():
        return jsonify({"error": "unknown scenario name"}), 400

    try:
        seed = int(data.get("seed", 42))
    except (TypeError, ValueError):
        return jsonify({"error": "seed must be an integer"}), 400

    if seed < 0:
        return jsonify({"error": "seed must be >= 0"}), 400

    push = bool(data.get("push", True))

    result = controller.run_scenario(
        name=data["name"],
        seed=seed,
        push=push,
    )
    status = 200 if "error" not in result else 400
    return jsonify(result), status


@app.route("/actuators", methods=["GET"])
@require_controller_auth
def list_actuators():
    return jsonify(controller.list_actuators())


@app.route("/actuator/<name>", methods=["GET"])
@require_controller_auth
def get_actuator(name):
    if not ACTUATOR_NAME_RE.match(name):
        return jsonify({"error": "invalid actuator name"}), 400
    result = controller.get_actuator_state(name)
    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/actuator/<name>/command", methods=["POST"])
@require_controller_auth
def command_actuator(name):
    if not ACTUATOR_NAME_RE.match(name):
        return jsonify({"error": "invalid actuator name"}), 400

    data, error = parse_json_object(["value"])
    if error:
        return error

    try:
        value = float(data["value"])
    except (TypeError, ValueError):
        return jsonify({"error": "value must be numeric"}), 400

    if value not in (0.0, 1.0):
        return jsonify({"error": "value must be 0 or 1 for actuator commands"}), 400

    result = controller.command_actuator(name, value)
    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "sensor_count": controller.list_sensors()["count"],
        "actuator_count": controller.list_actuators()["count"],
        "version": controller.simulation_state()["version"],
    })


@app.route("/capabilities", methods=["GET"])
@require_controller_auth
def capabilities():
    return jsonify(controller.capabilities())


def _parse_filters():
    rack_id = request.args.get("rack_id")
    sensor_type = request.args.get("sensor_type")

    if rack_id is not None:
        try:
            rack_id = int(rack_id)
        except ValueError:
            return None, None, (jsonify({"error": "rack_id must be an integer"}), 400)

    if sensor_type is not None and sensor_type not in ALLOWED_SENSOR_TYPES:
        return None, None, (jsonify({"error": f"sensor_type must be one of {', '.join(sorted(ALLOWED_SENSOR_TYPES))}"}), 400)

    return rack_id, sensor_type, None


@app.route("/sensors", methods=["GET"])
@require_controller_auth
def list_sensors():
    rack_id, sensor_type, error = _parse_filters()
    if error:
        return error
    return jsonify(controller.list_sensors(rack_id=rack_id, sensor_type=sensor_type))


@app.route("/sensors/readings", methods=["GET"])
@require_controller_auth
def sensor_readings():
    rack_id, sensor_type, error = _parse_filters()
    if error:
        return error
    return jsonify(controller.get_readings(rack_id=rack_id, sensor_type=sensor_type))


@app.route("/sensors/<name>/history", methods=["GET"])
@require_controller_auth
def sensor_history(name):
    if not SENSOR_NAME_RE.match(name):
        return jsonify({"error": "invalid sensor name"}), 400

    try:
        limit = int(request.args.get("limit", "60"))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400

    if limit < 1 or limit > 1000:
        return jsonify({"error": "limit must be between 1 and 1000"}), 400

    result = controller.get_history(name, limit=limit)
    status = 200 if "error" not in result else 404
    return jsonify(result), status


@app.route("/evaluation/score", methods=["GET"])
@require_controller_auth
def evaluation_score():
    return jsonify(controller.evaluate())


@app.route("/guardrail/events", methods=["GET"])
@require_controller_auth
def guardrail_events():
    limit = request.args.get("limit", "50")
    try:
        limit_value = int(limit)
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    if limit_value < 1 or limit_value > 1000:
        return jsonify({"error": "limit must be between 1 and 1000"}), 400
    return jsonify({"events": controller.get_guardrail_events(limit=limit_value)})


@app.route("/guardrail/events/export", methods=["GET"])
@require_controller_auth
def export_guardrail_events():
    fmt = request.args.get("format", "json")
    limit = request.args.get("limit", "200")
    try:
        limit_value = int(limit)
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400

    if limit_value < 1 or limit_value > 1000:
        return jsonify({"error": "limit must be between 1 and 1000"}), 400

    result = controller.export_guardrail_events(fmt=fmt, limit=limit_value)
    status = 200 if "error" not in result else 400
    return jsonify(result), status


@app.route("/guardrail/events/clear", methods=["POST"])
@require_controller_auth
def clear_guardrail_events():
    return jsonify(controller.clear_guardrail_events())

if __name__ == "__main__":
    # Controller runs at 127.<team>.254.1:6000 in the Docker deployment, where
    # it is started via gunicorn (gunicorn.conf.py), not this block -- that
    # path always binds 0.0.0.0 regardless of CONTROLLER_HOST, since a
    # container should accept any interface. This dev server path is for
    # local-deploy's start.ps1/start.sh, which may set CONTROLLER_PORT to
    # something other than 6000 -- notably, Chromium-based browsers (Chrome,
    # Edge, Opera) hard-block JavaScript from ever connecting to port 6000
    # (net::ERR_UNSAFE_PORT; it is treated the same as the historically
    # X11-abused port), so a browser page cannot call this API directly on
    # 6000 no matter how CORS is configured.
    host = os.getenv("CONTROLLER_HOST", "127.2.0.0")
    port = int(os.getenv("CONTROLLER_PORT", "6000"))
    app.run(host=host, port=port)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=59cb378a468ef210db27f86b0a2da48600cce4e5fc031121d7f5882ed3d0e97675034e7b4aba66178e4a1dca342674ca5769e7a8da1206779ab32260c06a3a88 sig=qK4P1wR1X92+UULETIL3zSVKACvYmwJnXGAiUMm8tEMY/TsyozYQcYG5gin06N00jbMzACOjUo5sNeS8qrPkVN3hxfafwfjkU7+gh3nXWiKuIKxpmAxIAV03vvVdPZ1Oz+ttHs4FlnkJXmEscfwBpwbVDT403vN9SI89h98YOdk0ldoMiWSOD4zEUby4jbkJdi1nymJOqI39klXJGfNYHYtX00FfrpH4UqCYJbT8jCFkEbBPkY7y+OE9kqW41lOgp8NyKKahHRZsIv1gxVWpACKPtWwNDOC7r5qer0Kifzn3B6ZgMbjYBbeYfsjoCEvX9gEY2dcu3jdbNzDbk4l+LLz+/p+K9iqKOP4reBeGXFeJu3jXzQREVoKGX9le9dSICS00AUTdrdn5+b+xJgqBe16wJ2MqWXPcDq4F+pzQ9EREqnTDwcERK/DQdzhNJ3J3blwxOKPzphmXXujrcAdXTCw6BCbRvfY85nK0rCOeqKf3xcsn6ZurggkmL4ro73I9+mXJ7aM5ly8ew+56VsAawy19UmtobnE3jXUpXrHhjUHGHjIUxQ22DreXhpX9eRC/ezfCn4AiUIllDY6nioB+zuXV2Tcyj21YceKbJXSleZ2wINhNeIm0hbp8ZERgeZn8QpyKQ6aHWQQ4Csqb6Tdo89DRKbHeB4sQhbFL7K0EOIUO7ryVBcSYLD83I77THsqXOqUj9rU+eQgoRq0248vyU2vgjwyoih6Ml1Dr8UpVdZX2vimFQUf9CH/FpnySFHHKzxyK5XUZYpbUm8CfjsAp3lINiEdHF7eKkXUrfO+ChXzGt7QhnAKwvE+0fyd78uG74u53u26JRYRBBBuft907OdCog1ep0kKAMcPMc5s9AGAepAiwuV3uKwZ/hVyNJYd3qjMGLBbgRkIAqkzKzeNJ2MXgxEGf7/nvnxOYoWCsqsrLKOykcb12yll0RoY9pF1fiIT/P1AeCfTMsH+n4MsOC2KwrBFS97N5MSbhHMcQLiHmnLoTiN1ACloC+lVS92WFN7dYE5WygkwxV+onnviq7o/mQIa5uA90KbcoY/bPMZD6+gNaoJiOHkkQSMcwX4/2yz2u24GdfflwGIUiwL+yzlk9FYTiNPR2Qzxr4sqV0N3tkY5cNQ+fxSbvicuPnY0BuMDAcPwFxzjJvngzgcGDJTb+dJEDM/uxPS2P0ZC4adnSzU2Za74aqT29l9kssHGR1osEDxM4bcoXtzr3+2GUuTHRk7ORUUieozDhZQLAWbhanDAI7TndtJlQxrcUkeh6w1VnpGPeDop8QOhl8eeTvewtD3CGIfdmcEcbVQOb8tAZLjcGHL9aD8B+2wcNG4L+tdBnCWu6NgLkndEO6P3UPA==
