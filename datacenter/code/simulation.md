# OT Simulation - Current Architecture and Operations

This document describes the current OT simulation implementation in this repository.

It covers:

- data center model
- sensor/actuator services
- controller responsibilities and APIs
- discovery behavior
- dashboard purpose and data flow
- Docker deployment and profile configuration
- validation workflows

---

# 1. Data Center Model

## Structure

The simulation models:

- 1 room
- 10 racks
- 20 logical servers per rack
- 2 sensor positions per rack: `top`, `bottom`
- 10 sensor types per position: `temperature`, `smoke`, `oxygen`, `proximity`, `humidity`, `pressure`, `co2`, `gas_agent`, `airflow`, `power`
- 8 actuators per rack: `gas_pump`, `door_lock`, `alarm`, `evac_light`, `hvac`, `exhaust_fan`, `sprinkler`, `power_breaker`

Total: `10 x 2 x 10 = 200` sensors and `10 x 8 = 80` actuators. All of them are
defined in `controller/DeviceCatalog.py`.

Servers are represented logically and do not run individual sensor containers.

---

# 2. Sensor and Actuator Placement

Per rack:

- top and bottom: every sensor type of the catalog
- actuators: every actuator type of the catalog

By default only `temperature`, `smoke`, `oxygen` and `proximity` get their own
container (80 containers); `SENSOR_CONTAINER_TYPES` changes that (`all` gives
200). Every other sensor exists as a virtual device inside the controller and is
readable through the controller API. A container registers to the controller.

---

# 3. Network Topology

## Docker network

Deployment uses a bridge subnet:

- `10.<team>.0.0/16`

Container addressing rules:

- controller: `10.<team>.254.1`
- dashboard: `10.<team>.254.2`
- sensors: `10.<team>.<rack>.<sensor-id>`

`team_id.txt` must contain an integer in `[1, 254]`.

## Sensor ID mapping

The last address octet of a sensor is `position index x 10 + type index`, where
the position order is `top`, `bottom` and the type order is the catalog order
(`temperature`, `smoke`, `oxygen`, `proximity`, `humidity`, `pressure`, `co2`,
`gas_agent`, `airflow`, `power`).

| Sensor Type | Position | ID |
|---|---|---|
| temperature | top | 0 |
| smoke | top | 1 |
| oxygen | top | 2 |
| proximity | top | 3 |
| temperature | bottom | 10 |
| smoke | bottom | 11 |
| oxygen | bottom | 12 |
| proximity | bottom | 13 |

---

# 4. Sensor Containers

Each sensor container:

- instantiates one sensor type
- exposes a Flask REST API
- requires Bearer token auth
- registers to the controller at startup
- listens on port `5000`

## Sensor API routes

All routes are under `/sensor/<type>`:

- `GET /read`
- `GET /status`
- `POST /failure/permanent`
- `POST /simulate`
- `POST /control/value`
- `POST /control/clear`

OpenAPI files for sensor APIs are in `datacenter/code/sensor/`:

- `TemperatureSensor.openapi30.yaml`
- `SmokeSensor.openapi30.yaml`
- `OxygenSensor.openapi30.yaml`
- `ProximitySensor.openapi30.yaml`

---

# 5. Controller

The controller is implemented in `datacenter/code/controlller_app.py` and `datacenter/code/controller/Controller.py`.

It provides:

- sensor registration/discovery
- simulation state and stepping
- scenario execution
- actuator command handling with hard guardrails
- Merkle root/proof integrity endpoints
- persistent guardrail audit events
- dashboard snapshot endpoint

Controller runs on port `6000`.

## Controller API surface (participant-facing)

- registration/discovery: `/register`, `/discover`
- state: `/datacenter`, `/dashboard/state`, `/simulation/state`
- simulation control: `/simulate/update`, `/simulation/tick`, `/simulate/scenario`, `/simulate/scenarios`
- integrity: `/integrity/root`, `/integrity/proof/<name>`
- actuators: `/actuators`, `/actuator/<name>`, `/actuator/<name>/command`
- guardrail audit: `/guardrail/events`, `/guardrail/events/export`, `/guardrail/events/clear`

The OpenAPI contract used for participants is in:

- `docs/api/controller.openapi30.yaml`

---

# 6. Discovery Behavior

Discovery iterates the modeled rack/sensor topology from `DataCenterModel` and probes each sensor URL:

- `GET <sensor-url>/sensor/<sensor-type>/status`

The probe carries the sensor token (`AUTH_TOKEN`, see the README). If
reachable, the sensor is registered with the controller.

The controller authenticates every other request to a sensor container (value
pushes, reads, fire and halon mode) with the same token.

This is model-driven discovery, not raw IP-range brute-force scanning.

---

# 7. Simulation Realism Model

The simulation contains both causal and physics-based behavior. The full model
is in `docs/specification/factory_model.md`; in short:

- weighted, unit-aware dependency propagation for direct updates
- per-rack operating baselines, drawn from the seed (workload, intake and
  exhaust temperature, cooling efficiency)
- rack physics that evolves over time: workload, stored heat, wetness,
  equipment damage, finite agent inventory
- first-order relaxation that is exact for any step size, toward targets that
  depend on actuators, workload, occupancy and wetness
- directional airflow that conserves what it moves, and same-measurand
  diffusion of the excess over baseline
- occupancy-driven proximity behavior
- true state vs measured state separation: each sensor has its own response
  time, calibration bias, slow drift, resolution and detection floor, and can
  report stale or missing values (`quality` in the API)
- sensor latency and noise
- actuator delay/ramp/effectiveness, health degradation and transient faults
- autonomous fires with fuel, residual smoulder and re-ignition

Code structure: `controller/SimulationEngine.py` holds the algorithms and keeps
no state. What the physics remembers lives in a `PlantState`
(`controller/PlantState.py`), shared through a `PlantStateGuard` that owns the
lock. `SensorController` is the only caller.

Runtime realism profiles are supported:

- `conservative`
- `realistic`
- `harsh`

Configured via environment variable:

- `SIMULATION_REALISM_PROFILE`

---

# 8. Dashboard

Dashboard service:

- backend: FastAPI
- routes: `GET /`, `GET /data`, `WS /ws`
- runs on port `8000`

The dashboard streams controller state from `/dashboard/state` and visualizes:

- registered sensors
- actuator commanded/effective states
- guardrail applied vs blocked decisions
- occupancy and profile diagnostics
- measurement error and actuator lag indicators

---

# 9. Docker Deployment

Deployment files are in `datacenter/code/docker-deploy/`:

- `Dockerfile.sensor`
- `Dockerfile.controller`
- `Dockerfile.dashboard`
- `autocompose.py`
- `deploy.sh`
- `deploy.ps1`

`autocompose.py`:

- reads and validates `team_id.txt`
- validates `SIMULATION_REALISM_PROFILE`
- generates `docker-compose.yml` for the controller, the dashboard and the
  sensor containers (80 with the default footprint)
- writes no secret into the file: every service reads `AUTH_TOKEN` from the
  git-ignored `docker-deploy/.env`, which `ensure_env.py` creates with a random
  value on first use (`deploy.sh` and `deploy.ps1` run it)

---

# 10. Validation Workflows

## Unit/integration tests

From `datacenter/code`:

```bash
python -m pytest -q
```

Coverage output is written to `htmlcov/`.

The concurrency tests (`tests/test_concurrency_integration.py` and the
lock tests of each component) run real threads released together by a barrier,
and fail if the threads did not overlap in time. To run them with threads that
execute in parallel, use a free-threaded Python (GIL off; tested with 3.14t) in
a separate virtual environment:

```bash
# Windows
py -3.14t -m venv .venv-ft && .venv-ft/Scripts/python -m pip install flask requests pytest pyyaml
.venv-ft/Scripts/python -m pytest -q -o addopts= tests/test_concurrency_integration.py tests/test_plant_state.py

# Linux/macOS
python3.14t -m venv .venv-ft && .venv-ft/bin/python -m pip install flask requests pytest pyyaml
.venv-ft/bin/python -m pytest -q -o addopts= tests/test_concurrency_integration.py tests/test_plant_state.py
```

## End-to-end smoke

From `datacenter/code/docker-deploy`:

```bash
./e2e_smoke.sh
```

This script validates:

- authenticated route access
- scenario + simulation flow
- guardrail block/allow behavior
- integrity proof verification

---

# 11. Current Key Paths

- controller app: `datacenter/code/controlller_app.py`
- sensor app: `datacenter/code/sensor_app.py`
- controller core: `datacenter/code/controller/`
- sensor API factory: `datacenter/code/api/SensorFactory.py`
- dashboard: `datacenter/code/dashboard/`
- tests: `datacenter/code/tests/`
<!-- CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=85ac3f3097a1822749b9eeffabfa2d2aae2ea28cc01c2941a7086b8016f70eb4e1df192d5d936b0c59e5f259404ab15a98cc29c37aa18970e1ab8592a3687c7b sig=A0BUK2/si+mIWR4EL2DxKx2EDE7VOe8KDEA3skapXssvy4Sz7hYVgA0A9YyhT8oMr4EfqqQtjUmV9QsEqTKCxOUzLAWh/JwX0o6jXyFDLGYuw/FyvDCOxw5pYCRm8ti+QATgmhxjA6gi1ePQRD8yuNdris5ZDK+mswm44iWtqALmz/gfZYYNDEnPfEJ722mgQALYGvxJX2EPFLR9T6rvHgfcYgzOaNbrGNZyY3LoCI8d1GfPrtgv9k3nJ0+IFKkQ94PHoy55qZ2uArSP2P+iRa2vDcWc23hP54tPyyHeUQlKjjpWiDSDwGIdTQGJoUGNdHh3mrf1objkDsmm+efBk50Xzyuv1c5MjkQHQ44VVGJvrhuYTRi14ya0EePNcGoQE2RBJnKnQ0hm/B9PAWuJ0mgN9cHNGnib/mT9V/4j0HdIORiP58oKRH4QP8WvPGBzEA3f+ffY5LAYsYpV8h9zBQ8MfpUMMX+AOR8LH40DgRq3qAkH3mZVJllg+rVZaVJylquTVZJzfYbog/WWmXV6ZLrqqKOrkAQLFaChb+3bILtm6xy1K6/JhXnt79DUAZG4L9Acuaenqo0W5J0kmoP2YBBrCoE/I7lJsggr7ZWtG3Xb804D2Z/3FPaqHOcMBum/4her5gTDVJGUj+FNsaqa+GSZuKc7SkPbrNr3ZISTRWhYCmM+xDEgV5UNv2XpfnUWrOMy6jcpL8kaH/9DJyQgy7+duM1+rsPqFtnbtJSD1q7y2oiHvrCTMF/Yldl6/v6IQ1lDcYZCmQ8P9CZQfHdQZU/dvBSjT3ayAIPVtWa6IIpZSAuNd0j0PKH30jgv/1n1i4Pbzkk96FiTCUoRHnOR9J9tgWRnfeNJG8n2nEokbPqv8uAcxp8LaZRR+PKNw0OMkAxJrjyS6ugOMo04RO6oIBVXMX+WSXh7igSWfubw8xSyei8xra23cGlEkRgBmU3qKRX0F4CXHLxaavHg9dtrz5LRB3oZjxBKesq4DjTGFMzlHUsobRrbzOrcpbkNP01TvxsyrKHr1Fa1wkt9kTHceq/wBcHS9PLdQVWgSREoeqRVVdrH4LwX6E4vLXAPcD7B1by/DtaWGScNiW1MKpQUYWVlL3biwVxslQZWaWOJsPXoJivTYSU5ubWmVZUafonNI52/dBJveSAMjMhYkQzyScon8EBlGVoLv68BIHi+ntNQpc3OIwtAGXSateOpH2KyKAWsFBokpZ4io5j0EXjGI1FSUBHdMkS9tpgkrUMR3SmWWLSi01AlCQbnnu6efKAZKTkLBt49b0vRL43TY1aaUg0+uFKIa5mIhkrqdCHzJ8os2kE4f+CZPrz+SkBWYOZBmRGQ+RhAu4xULmLGkkdvvA== -->
