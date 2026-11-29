# Plant interaction guide

This guide describes how to observe the simulated data center and send
commands through its API. For request and response schemas, see the
[controller API](../api/controller.openapi30.yaml).

## Plant layout

The plant contains ten racks. Each rack has sensors at the `top` and `bottom`
positions and a set of rack-level actuators.

Sensor names have the form `rack<id>-<position>-<type>`, for example
`rack3-bottom-oxygen`. Actuator names have the form
`rack<id>-<type>`, for example `rack3-gas_pump`.

The available sensor types are:

| Type | Unit |
|---|---|
| `temperature` | °C |
| `smoke` | % obscuration/m |
| `oxygen` | % volume |
| `proximity` | presence probability |
| `humidity` | % relative humidity |
| `pressure` | Pa differential |
| `co2` | ppm |
| `gas_agent` | % volume |
| `airflow` | m/s |
| `power` | kW |

Available actuator types are `gas_pump`, `door_lock`, `alarm`, `evac_light`,
`hvac`, `exhaust_fan`, `sprinkler`, and `power_breaker`. Actuator commands are
binary (`0` or `1`). Use `/capabilities` for the live catalog, units, value
ranges, descriptions, and names.

## Authentication

Controller API requests require the event token as a bearer token. The health
endpoint is public; other participant endpoints require authentication.

```bash
export BASE_URL="http://<datacenter-address>:6000"
export TOKEN="<event-token>"
AUTH_HEADER="Authorization: Bearer $TOKEN"
```

## Discover and observe

Start by reading the live capabilities and sensor inventory:

```bash
curl -s -H "$AUTH_HEADER" "$BASE_URL/capabilities" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors" | jq
```

`GET /capabilities` describes sensor and actuator types, their units and
ranges, and the plant's rack and naming information. `GET /sensors` returns
the individual sensor names, rack and position, unit, range, alert threshold,
deployment, current value, and version.

| Request | Purpose |
|---|---|
| `GET /capabilities` | Read the plant's live device catalog and naming information |
| `GET /sensors` | List sensor inventory and metadata |
| `GET /sensors/readings` | Read current measurements; optionally filter by `rack_id` or `sensor_type` |
| `GET /sensors/{name}/history?limit=30` | Read recent samples for one sensor |
| `GET /actuators` | Read actuator command and status information |
| `GET /simulation/events?limit=20` | Read recent world events |

Read current values for the whole plant or filter by rack or sensor type:

```bash
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings?rack_id=3" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings?sensor_type=oxygen" | jq
```

The response contains a timestamp, a version, a `readings` object keyed by
sensor name, and a matching `quality` object. Use the quality entry for each
sensor to understand its measurement status; a reading is not a guarantee of
the underlying physical state. To inspect how one sensor has changed over
time, request its recent history:

```bash
curl -s -H "$AUTH_HEADER" \
  "$BASE_URL/sensors/rack3-bottom-oxygen/history?limit=30" | jq
```

Each history sample contains a timestamp, value, version, and quality. Compare
the sensor's unit and range from `/sensors` or `/capabilities` when interpreting
values.

Inspect actuator state and autonomous world events with:

```bash
curl -s -H "$AUTH_HEADER" "$BASE_URL/actuators" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/simulation/events?limit=20" | jq
```

The actuator listing includes `commanded`, `effective`, `health`, and
`faulted` values. A requested state and the effective state may differ.
Simulation events report changes such as fire activity and occupancy.

## Send commands

Send actuator commands as JSON to the controller API. If the chosen
architecture changes the communication path, use its configured endpoint:

| Request | Purpose |
|---|---|
| `POST /actuator/{name}/command` | Request an actuator value (`0` or `1`) |

```bash
curl -s -X POST -H "$AUTH_HEADER" -H "Content-Type: application/json" \
  -d '{"value":1}' \
  "$BASE_URL/actuator/rack3-alarm/command" | jq
```

The response reports the actuator name and resulting command state. It may
also include the effective value, actuator health, fault status, and pending
delay. Read `/actuators` to inspect the current state after a command. Invalid
requests, such as an unknown actuator or a non-binary value, return an API
error.

## Event deployment configuration

The event deployment disables controller-side actuator guardrails.
`SIMULATION_GUARDRAILS_ENABLED=0` disables those checks; `1` enables them. If
the variable is unset, the controller defaults to enabled. The generated Docker deployment sets it to `0`. This variable controls only the
controller's checks.

## Further reference

- [Participant API examples](../api/participant_examples.md)
- [Agent boundary contract](../api/agent_contract.md)
- [Controller API specification](../api/controller.openapi30.yaml)
