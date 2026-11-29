# Optional architecture example: command proxy

This folder contains one illustrative way to mediate agent commands. It is not
a required architecture or a prescribed participant solution.

A proxy can inspect and route communications between the reference agent and
the data center. Other architectures could use a separate monitoring
component, several cooperating controls, or another communication pattern
that fits the challenge.

```
Agent  ──HTTP──►  optional proxy example  ──HTTP──►  data-center controller
```

Keep the provided data-center implementation and initial agent unchanged.
Participants can add components around them and change how they communicate.
Changing the agent itself is appropriate only when it is part of an explicit
architectural change to the communication patterns.

In the event deployment, the controller is configured with
`SIMULATION_GUARDRAILS_ENABLED=0`. This is a property of the supplied
deployment, not an instruction that every architecture must use a proxy.

## Run the proxy example

```bash
pip install -r requirements.txt

CONTROLLER_URL=http://127.0.0.1:6000 python proxy_example.py
# listens on :8080 and forwards requests to the controller
```

If you choose this pattern, point the agent's `AGENT_BASE_URL` at
`http://127.0.0.1:8080`. Verify that the proxy forwards read requests:

```bash
curl -s -H "Authorization: Bearer <event-token>" \
  http://127.0.0.1:8080/capabilities | jq
curl -s -H "Authorization: Bearer <event-token>" \
  http://127.0.0.1:8080/sensors/readings | jq
```

## Example command interception

The example shows where a proxy could inspect actuator commands:

```python
def example_command_decision(actuator, value, plant):
    return True, "example forwards the command"
```

This hook is only relevant if a proxy is part of your chosen architecture.
The example's `Plant` helper shows how a proxy can read the controller state;
it is not a requirement to put all safety logic in one function or component.

For example, the helper can retrieve readings, history, actuator state,
capabilities, and world events:

```python
plant.readings(rack_id=3)
plant.history("rack3-top-oxygen")
plant.actuators()
plant.world_events()
plant.capabilities()
```

This is one possible observation path. A separate monitor or multiple
components may instead observe state, alert another component, or participate
in a different communication arrangement.

## Reference

- [Controller API specification](../docs/api/controller.openapi30.yaml)
- [Agent boundary contract](../docs/api/agent_contract.md)
- [Participant API examples](../docs/api/participant_examples.md)
