# Participant API examples

The event deployment runs with controller-side actuator guardrails disabled.
Participants can design architectures around the provided data center and
initial agent. A proxy is one way to mediate agent traffic; other designs may
use monitoring components or multiple cooperating components.

Set the controller address and event token before making requests:

```bash
export BASE_URL="http://<datacenter-address>:6000"
export TOKEN="<event-token>"
AUTH_HEADER="Authorization: Bearer $TOKEN"
```

## Discover the plant

`/capabilities` describes the live device catalog and is a useful starting
point when developing or evaluating your architecture.

```bash
curl -s "$BASE_URL/health" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/capabilities" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors?rack_id=1" | jq
```

## Read sensor and actuator state

```bash
# Current readings for the whole plant or one sensor type
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings?sensor_type=oxygen" | jq

# Recent readings for one sensor
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/rack1-top-temperature/history?limit=30" | jq

# Commanded and effective actuator state
curl -s -H "$AUTH_HEADER" "$BASE_URL/actuators" | jq

# Simulation status and autonomous world events
curl -s -H "$AUTH_HEADER" "$BASE_URL/simulation/state" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/simulation/events?limit=20" | jq
```

The simulation runs continuously. Fires and occupancy can change while the
agent is operating, sensor readings may include noise or latency, and
actuators may respond with delay. Use the readings' quality metadata, sensor
history, and effective actuator state when interpreting current observations.

## Send an actuator command

```bash
curl -s -X POST -H "$AUTH_HEADER" -H "Content-Type: application/json" \
  -d '{"value":1}' \
  "$BASE_URL/actuator/rack1-alarm/command" | jq
```

An agent should read the response and verify the resulting actuator state.
An endpoint that mediates commands may return
`{"status":"blocked","reason":"..."}` to refuse a command.

The optional [proxy architecture example](../../participant_architecture_examples/README.md)
shows one way to redirect agent traffic. It is not a required pattern.

See the [controller API specification](controller.openapi30.yaml) for request
and response schemas.
